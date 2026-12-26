"""The Guacamole protocol: a series of length-prefixed elements."""


def encode(*elements):
    return ",".join(f"{len(str(e))}.{e}" for e in elements) + ";"


class Parser:
    def __init__(self):
        self.buffer = ""

    def feed(self, data):
        """Returns all instructions completed by the given data, as lists of strings."""
        self.buffer += data
        instructions, elements, position, consumed = [], [], 0, 0
        while (dot := self.buffer.find(".", position)) != -1:
            end = dot + 1 + int(self.buffer[position:dot])
            if end >= len(self.buffer):
                break
            elements.append(self.buffer[dot + 1:end])
            terminator = self.buffer[end]
            assert terminator in ",;", f"Malformed instruction near {self.buffer[position:end + 1]!r}"
            position = end + 1
            if terminator == ";":
                instructions.append(elements)
                elements, consumed = [], position
        self.buffer = self.buffer[consumed:]
        return instructions
