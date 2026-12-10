"""One gene with two alleles under one of the five school inheritance modes (docs/V03-ARCH.md §4.1).

A genotype is a pair of chromosome tokens, the dominant allele first:

    autosomal (AD, AR)   ("A","A") ("A","a") ("a","a")                    either sex
    X-linked  (XD, XR)   ("XA","XA") ("XA","Xa") ("Xa","Xa") for a woman; ("XA","Y") ("Xa","Y") for a man
    Y-linked  (Y)        ("X","X") for a woman; ("X","Y*") ("X","Y") for a man, Y* carries the trait

A state is ``(sex, genotype)``. In the dominant modes the disease allele is the dominant letter,
in the recessive modes the recessive one. Transmission weights are whole numbers of eighths, so
the inference on top of this module runs on integers and only the final ratios are fractions.
"""

from __future__ import annotations

MODES = ("AD", "AR", "XD", "XR", "Y")
MODE_ZH = {"AD": "常染色体显性遗传", "AR": "常染色体隐性遗传", "XD": "伴 X 染色体显性遗传", "XR": "伴 X 染色体隐性遗传",
           "Y": "伴 Y 染色体遗传"}
MODE_EN = {"AD": "autosomal dominant", "AR": "autosomal recessive", "XD": "X-linked dominant", "XR": "X-linked recessive",
           "Y": "Y-linked"}
SEXES = ("male", "female")
EVENTS = ("affected", "normal", "carrier", "male", "female")

Geno = tuple[str, str]
State = tuple[str, Geno]


class Law:
    """Genotypes, phenotypes, transmission and notation of one mode."""

    def __init__(self, mode: str, dom: str = "A", rec: str = "a"):
        if mode not in MODES:
            raise ValueError(mode)
        self.mode, self.dom, self.rec = mode, dom, rec
        self.autosomal = mode in ("AD", "AR")
        self.dominant = mode in ("AD", "XD")
        self.written = mode != "Y"  # Y-linked inheritance has no genotype notation at school
        if self.autosomal:
            hi, lo = dom, rec
            both = [(hi, hi), (hi, lo), (lo, lo)]
            self._genos = {"male": both, "female": both}
            self._bad = hi if self.dominant else lo
        elif mode == "Y":
            hi, lo = "X", "X"
            self._genos = {"male": [("X", "Y*"), ("X", "Y")], "female": [("X", "X")]}
            self._bad = "Y*"
        else:
            hi, lo = "X" + dom, "X" + rec
            self._genos = {"male": [(hi, "Y"), (lo, "Y")], "female": [(hi, hi), (hi, lo), (lo, lo)]}
            self._bad = hi if self.dominant else lo
        self._rank = {tok: n for n, tok in enumerate(dict.fromkeys((hi, lo, "Y*", "Y")))}
        self._kids: dict[tuple[State, State], dict[State, int]] = {}
        self._literal = {"".join(g): g for sex in SEXES for g in self._genos[sex]} if self.written else {}

    # ---- genotypes and phenotypes

    def genotypes(self, sex: str) -> list[Geno]:
        """Genotypes of one sex, dominant first; of an unknown sex: the man's, then the woman's."""
        if sex in SEXES:
            return list(self._genos[sex])
        return list(dict.fromkeys(self._genos["male"] + self._genos["female"]))

    def states(self, sex: str) -> list[State]:
        return [(s, g) for s in (SEXES if sex == "unknown" else (sex,)) for g in self._genos[s]]

    def copies(self, g: Geno) -> int:
        """How many copies of the disease allele the genotype holds."""
        return g.count(self._bad)

    def affected(self, state: State) -> bool:
        sex, g = state
        n = self.copies(g)
        if self.mode == "AR":
            return n == 2
        if self.mode == "XR":
            return n == (1 if sex == "male" else 2)  # a man has one X
        return n >= 1

    def carrier(self, state: State) -> bool:
        """Holds the disease allele without being affected (携带者)."""
        return self.copies(state[1]) >= 1 and not self.affected(state)

    def sex_of(self, g: Geno) -> str | None:
        """The sex a genotype belongs to; None when the gene is autosomal."""
        if self.autosomal:
            return None
        return "male" if g[1].startswith("Y") else "female"

    # ---- transmission

    def join(self, pa: str, pb: str) -> tuple[str | None, Geno]:
        """The child from the father's gamete ``pa`` and the mother's ``pb``: (sex, genotype).
        The sex is None for an autosomal gene (the gamete does not decide it)."""
        g = tuple(sorted((pa, pb), key=self._rank.__getitem__))
        if self.autosomal:
            return None, g  # type: ignore[return-value]
        return ("male" if pa.startswith("Y") else "female"), g  # type: ignore[return-value]

    def child(self, father: State, mother: State) -> dict[State, int]:
        """state of one child -> weight in eighths (the weights add up to 8)."""
        key = (father, mother)
        out = self._kids.get(key)
        if out is None:
            out = {}
            for pa in father[1]:
                for pb in mother[1]:
                    sex, g = self.join(pa, pb)
                    for s, w in ((("male", 1), ("female", 1)) if sex is None else ((sex, 2),)):
                        out[(s, g)] = out.get((s, g), 0) + w
            self._kids[key] = out
        return out

    @staticmethod
    def gametes(g: Geno) -> list[str]:
        """The different gametes of a genotype, in the order they are written."""
        return list(dict.fromkeys(g))

    # ---- notation

    def parse(self, text: str) -> Geno | None:
        """``Aa`` / ``XAXa`` / ``XaY`` as a genotype of this mode, else None."""
        return self._literal.get(text)

    @staticmethod
    def literal(g: Geno) -> str:
        return "".join(g)

    @staticmethod
    def token_tex(tok: str) -> str:
        return f"X^{{{tok[1:]}}}" if len(tok) == 2 and tok[0] == "X" else tok

    def tex(self, g: Geno) -> str:
        return "".join(self.token_tex(tok) for tok in g)

    def spoken(self, g: Geno) -> str:
        """大 A 小 a；X 大 A X 小 a；X 小 a Y."""

        def allele(letter: str) -> str:
            return ("大 " if letter == self.dom else "小 ") + letter

        return " ".join("X " + allele(tok[1:]) if len(tok) == 2 and tok[0] == "X" else tok if tok in ("X", "Y") else allele(tok)
                        for tok in g)
