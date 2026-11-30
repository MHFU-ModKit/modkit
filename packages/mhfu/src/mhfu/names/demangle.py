# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""CodeWarrior's C++ mangling (the game's compiler, and the MHP2G decomp's symbols) read back:
`act_ck__7ObjBaseFUcUc` is `ObjBase::act_ck(unsigned char, unsigned char)`."""

from __future__ import annotations

__all__ = ["demangle"]

_BUILTIN = {
    "v": "void",
    "b": "bool",
    "c": "char",
    "w": "wchar_t",
    "s": "short",
    "i": "int",
    "l": "long",
    "x": "long long",
    "f": "float",
    "d": "double",
    "r": "long double",
    "e": "...",
}
_OPERATORS = {
    "__nw": "operator new",
    "__dl": "operator delete",
    "__nwa": "operator new[]",
    "__dla": "operator delete[]",
    "__as": "operator=",
    "__eq": "operator==",
    "__ne": "operator!=",
    "__cl": "operator()",
    "__vc": "operator[]",
}


class _Bad(ValueError):
    pass


def demangle(symbol: str) -> str:
    """The C++ the symbol names; a symbol that is not mangled comes back as it is."""
    separator = symbol.find("__", 1)
    while separator > 0:
        try:
            return _Reader(symbol[separator + 2 :]).entity(symbol[:separator])
        except _Bad:
            separator = symbol.find("__", separator + 1)
    return symbol


class _Reader:
    def __init__(self, text: str) -> None:
        self.text, self.position = text, 0

    def peek(self) -> str:
        return self.text[self.position] if self.position < len(self.text) else ""

    def take(self, char: str) -> bool:
        if self.peek() == char:
            self.position += 1
            return True
        return False

    def end(self) -> bool:
        return self.position == len(self.text)

    def entity(self, name: str) -> str:
        """`name` and what follows it: a qualifier, then `F` and the parameters, or nothing for
        a data member."""
        scope = self.scope() if self.peek().isdigit() or self.peek() == "Q" else []
        const = self.text[self.position : self.position + 2] == "CF" and self.take("C")
        if self.end():
            if not scope:
                raise _Bad(name)
            return "::".join([*scope, _special(name, scope)])
        if not self.take("F"):
            raise _Bad(self.text)
        params = self.params(stop="")
        return "::".join([*scope, _special(name, scope)]) + f"({params})" + " const" * const

    def params(self, stop: str) -> str:
        out = []
        while not self.end() and self.peek() != stop:
            out.append(self.type())
        return ", ".join(type_name for type_name in out if type_name != "void" or len(out) > 1)

    def number(self) -> int:
        start = self.position
        while self.peek().isdigit():
            self.position += 1
        if start == self.position:
            raise _Bad(self.text)
        return int(self.text[start : self.position])

    def name(self) -> str:
        length = self.number()
        text = self.text[self.position : self.position + length]
        if len(text) != length:
            raise _Bad(self.text)
        self.position += length
        return _template(text)

    def scope(self) -> list[str]:
        """`7ObjBase`, or `Q23std9exception` for nested names."""
        if not self.take("Q"):
            return [self.name()]
        count = self.peek()
        if not count.isdigit():
            raise _Bad(self.text)
        self.position += 1
        return [self.name() for _ in range(int(count))]

    def type(self) -> str:
        char = self.peek()
        if not char:
            raise _Bad(self.text)
        if char.isdigit() or char == "Q":
            return "::".join(self.scope())
        self.position += 1
        if char in _BUILTIN:
            return _BUILTIN[char]
        if char in "US":
            base = self.type()
            return ("unsigned " if char == "U" else "signed ") + base
        if char in "CV":
            word = "const" if char == "C" else "volatile"
            inner = self.type()
            return f"{inner} {word}" if inner.endswith(("*", "&")) else f"{word} {inner}"
        if char in "PR":
            return self.type() + ("*" if char == "P" else "&")
        if char == "A":
            length = self.number()
            if not self.take("_"):
                raise _Bad(self.text)
            return f"{self.type()}[{length}]"
        if char == "F":
            params = self.params(stop="_")
            if not self.take("_"):
                raise _Bad(self.text)
            return f"{self.type()} ({params})"
        if char == "M":
            cls = "::".join(self.scope())
            return f"{self.type()} {cls}::*"
        raise _Bad(self.text)


def _special(name: str, scope: list[str]) -> str:
    if name in ("__ct", "__dt") and scope:
        base = scope[-1].partition("<")[0]
        return base if name == "__ct" else f"~{base}"
    return _OPERATORS.get(name, name)


def _template(text: str) -> str:
    """`Singleton<4Book>` is `Singleton<Book>`; an argument that is not a type stays as it is."""
    head, bracket, rest = text.partition("<")
    if not bracket or not rest.endswith(">"):
        return text
    args, depth, start = [], 0, 0
    body = rest[:-1]
    for position, char in enumerate(body + ","):
        depth += (char == "<") - (char == ">")
        if char == "," and depth == 0:
            args.append(body[start:position])
            start = position + 1
    out = []
    for arg in args:
        try:
            reader = _Reader(arg)
            type_name = reader.type()
            out.append(type_name if reader.end() else arg)
        except _Bad:
            out.append(arg)
    return f"{head}<{', '.join(out)}>"
