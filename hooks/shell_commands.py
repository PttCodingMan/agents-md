"""把 shell 指令拆成簡單指令，不執行也不展開變數。"""
import re
from dataclasses import dataclass, field

PLAIN_TEXT = re.compile(r"[^\s;&|()<>'\"\\$`#]+")
DOUBLE_QUOTED_TEXT = re.compile(r"[^\"\\$`]+")
REDIRECT = re.compile(r"&>>?|<<<|<<-?|>>|[<>]&|<>|>\||[<>]")


class ParseError(Exception):
    pass


@dataclass
class Command:
    words: list = field(default_factory=list)
    # 每個元素是一組在子 shell 執行的指令，來源是 $(...)、反引號或 <(...)
    substitutions: list = field(default_factory=list)


def parse(script):
    """回傳 list，元素是 Command；用括號包起來的子 shell 則是巢狀的 list。"""
    return _Scanner(script).commands()


class _Scanner:
    def __init__(self, text):
        self.text = text
        self.position = 0
        self.pending_heredocs = []

    def commands(self, closing=None):
        found, command, word, redirect = [], Command(), None, None

        def end_word():
            nonlocal word, redirect
            if word is None:
                return
            text = "".join(word)
            if redirect is None:
                command.words.append(text)
            elif redirect.startswith("<<") and redirect != "<<<":
                self.pending_heredocs.append((text, redirect == "<<-"))
            word = redirect = None

        def end_command():
            nonlocal command
            end_word()
            if command.words or command.substitutions:
                found.append(command)
            command = Command()

        while self.position < len(self.text):
            char = self.text[self.position]
            if self.text.startswith("\\\n", self.position):
                self.position += 2
            elif char == "\n":
                end_command()
                self.position += 1
                self.skip_heredocs()
            elif char.isspace():
                end_word()
                self.position += 1
            elif char == "#" and word is None:
                end = self.text.find("\n", self.position)
                self.position = end if end >= 0 else len(self.text)
            elif self.text.startswith(("<(", ">("), self.position):
                word = word or []
                self.position += 2
                word.append(self.substitution(command, self.position - 2))
            elif char in "<>" or self.text.startswith("&>", self.position):
                if word and "".join(word).isdigit():
                    word = None
                end_word()
                operator = REDIRECT.match(self.text, self.position)
                redirect = operator[0]
                self.position = operator.end()
            elif char == "(":
                end_command()
                self.position += 1
                found.append(self.commands(closing=")"))
            elif char == ")" and closing:
                end_command()
                self.position += 1
                return found
            elif char in ";&|)":
                end_command()
                self.position += 1
            else:
                word = word if word is not None else []
                self.word_part(word, command)
        if closing:
            raise ParseError("括號沒有結尾")
        end_command()
        return found

    def word_part(self, word, command):
        char = self.text[self.position]
        if char == "'":
            word.append(self.until("'", self.position + 1))
        elif char == '"':
            self.double_quoted(word, command)
        elif self.text.startswith("$'", self.position):
            self.ansi_quoted(word)
        elif char == "\\":
            word.append(self.text[self.position + 1:self.position + 2])
            self.position += 2
        elif char in "$`":
            self.expansion(word, command)
        elif plain := PLAIN_TEXT.match(self.text, self.position):
            word.append(plain[0])
            self.position = plain.end()
        else:
            word.append(char)
            self.position += 1

    def until(self, end, start):
        stop = self.text.find(end, start)
        if stop < 0:
            raise ParseError(f"{end} 沒有結尾")
        self.position = stop + len(end)
        return self.text[start:stop]

    def ansi_quoted(self, word):
        self.position += 2
        while self.position < len(self.text) and self.text[self.position] != "'":
            step = 2 if self.text[self.position] == "\\" else 1
            word.append(self.text[self.position:self.position + step])
            self.position += step
        self.until("'", self.position)

    def double_quoted(self, word, command):
        self.position += 1
        while self.position < len(self.text):
            char = self.text[self.position]
            if char == '"':
                self.position += 1
                return
            if char == "\\":
                escaped = self.text[self.position + 1:self.position + 2]
                word.append(escaped if escaped in '"\\$`' else "" if escaped == "\n" else "\\" + escaped)
                self.position += 2
            elif char in "$`":
                self.expansion(word, command)
            else:
                plain = DOUBLE_QUOTED_TEXT.match(self.text, self.position)
                word.append(plain[0])
                self.position = plain.end()
        raise ParseError('" 沒有結尾')

    def expansion(self, word, command):
        start = self.position
        if self.text[start] == "`":
            self.position += 1
            while self.position < len(self.text) and self.text[self.position] != "`":
                self.position += 2 if self.text[self.position] == "\\" else 1
            script = self.text[start + 1:self.position]
            self.until("`", self.position)
            command.substitutions.append(parse(script.replace("\\`", "`")))
            word.append(f"$({script})")
        elif self.text.startswith("$((", start):
            word.append(self.arithmetic())
        elif self.text.startswith("$(", start):
            self.position += 2
            word.append(self.substitution(command, start))
        elif self.text.startswith("${", start):
            word.append("${" + self.until("}", start + 2) + "}")
        else:
            word.append("$")
            self.position += 1

    def arithmetic(self):
        start, depth = self.position, 0
        self.position += 1
        while self.position < len(self.text):
            depth += {"(": 1, ")": -1}.get(self.text[self.position], 0)
            self.position += 1
            if depth == 0:
                return self.text[start:self.position]
        raise ParseError("括號沒有結尾")

    def substitution(self, command, start):
        command.substitutions.append(self.commands(closing=")"))
        return self.text[start:self.position]

    def skip_heredocs(self):
        for delimiter, strips_tabs in self.pending_heredocs:
            indent = r"\t*" if strips_tabs else ""
            end = re.compile(rf"^{indent}{re.escape(delimiter)}$", re.M).search(self.text, self.position)
            self.position = min(end.end() + 1, len(self.text)) if end else len(self.text)
        self.pending_heredocs = []
