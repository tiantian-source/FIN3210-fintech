"""Offline excerpt from the FXShield Qwen response renderer."""

import re
from decimal import Decimal


class Explanation:
    """Only send complete, checked sentences. Every displayed figure is resolved locally."""

    def __init__(self, metrics, emit):
        self.metrics = metrics
        self.emit = emit
        self.buf = ""
        self.text = ""
        self.rejected = False

    def accept(self, sentence):
        stripped = re.sub(r"\{\{[a-z_0-9]+\}\}", "", sentence)
        refs = re.findall(r"\{\{([a-z_0-9]+)\}\}", sentence)
        if (
            not sentence.strip()
            or len(sentence) > 320
            or any(k not in self.metrics for k in refs)
            or re.search(
                r"[\d零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟%％{}<>]|https?:|sk-|reasoning_content|system prompt|已(执行|成交|保存|修改|更新)",
                stripped,
                re.I,
            )
        ):
            if sentence.strip():
                self.rejected = True
            return

        def fact(m):
            v = self.metrics[m[1]]
            value = v["value"]
            if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                value = format(Decimal(value), ",f")
                if "." in value:
                    value = value.rstrip("0").rstrip(".")
            return value + " " + v["unit"]

        line = re.sub(r"\{\{([a-z_0-9]+)\}\}", fact, sentence)
        self.text += line
        if self.emit:
            self.emit(dict(type="text", text=line))

    def chunk(self, delta):
        self.buf += delta
        while m := re.search("[。！？；\n]", self.buf):
            self.accept(self.buf[: m.end()])
            self.buf = self.buf[m.end() :]
