"""Reguły zryczałtowanego podatku od wypłat dla osób z zagranicy: ryczałt od usług i dywidenda."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_nierezydent import DaneDywidendyNierezydenta, DaneRyczaltuNierezydenta
from eliczydlo.moduly.place.podstawy import OP_63_1, PIT_29_2, PIT_30A_1_4, PIT_41_9A, PIT_41_12
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stawka ustawowa 20 % obowiązuje od wypłat po 8 stycznia 2025 r., od stanu prawnego DU/2025/163.
OD_RYCZALT = date(2025, 1, 9)
# Stawka 19 % dla dywidend obowiązuje od 1 kwietnia 2026 r., od stanu prawnego DU/2026/592.
OD_DYWIDENDA = date(2026, 4, 1)

_PODSTAWY_ZAOKRAGLENIA: tuple[Podstawa, ...] = (OP_63_1,)
# Wybór stawki to mniejsza z ustawowej i z umowy, bo umowa tylko obniża podatek.
_PODSTAWY_STAWKI: tuple[Podstawa, ...] = (PIT_29_2, PIT_41_9A)


def ryczalt_nierezydenta(r: Rachunek, d: DaneRyczaltuNierezydenta) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    podstawa = _podstawa(r, przychod)
    ustawowa = r.przepis("place.ryczalt_nierezydenta_stawka")
    stawka = _stawka(r, ustawowa, d.stawka_umowy, d.certyfikat_uwzgledniany)
    surowy = r.iloczyn("podatek_surowy", "Podatek przed zaokrągleniem", podstawa, stawka)
    podatek = r.zaokraglij(
        "podatek", "Zryczałtowany podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, _PODSTAWY_ZAOKRAGLENIA,
    )
    return r.wynik(podatek)


def dywidenda_nierezydenta(r: Rachunek, d: DaneDywidendyNierezydenta) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    podstawa = _podstawa(r, przychod)
    ustawowa = r.przepis("place.ryczalt_30a_stawka")
    stawka = _stawka(r, ustawowa, d.stawka_umowy, d.certyfikat_uwzgledniany)
    nadwyzka = _nadwyzka_ponad_prog(r, d, podstawa, stawka, ustawowa)
    po_progu = r.iloczyn("po_progu", "Nadwyżka ze stawką ustawową", nadwyzka, ustawowa, przepisy=(PIT_41_12,))
    reszta = r.roznica("reszta", "Podstawa ponad nadwyżkę", podstawa, nadwyzka, przepisy=(PIT_41_12,))
    od_reszty = r.iloczyn("od_reszty", "Podatek od reszty podstawy", reszta, stawka)
    surowy = r.suma("podatek_surowy", "Podatek przed zaokrągleniem", po_progu, od_reszty)
    podatek = r.zaokraglij(
        "podatek", "Zryczałtowany podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, _PODSTAWY_ZAOKRAGLENIA,
    )
    return r.wynik(podatek)


def _podstawa(r: Rachunek, przychod: Kwota) -> Kwota:
    return r.zaokraglij("podstawa", "Podstawa podatku", przychod, Zaokraglenie.ZLOTY_OD_50_GR, _PODSTAWY_ZAOKRAGLENIA)


def _stawka(r: Rachunek, ustawowa: Kwota, stawka_umowy: Decimal | None, certyfikat_uwzgledniany: bool) -> Kwota:
    if stawka_umowy is None:
        return ustawowa
    # Bez certyfikatu ważnego w dniu wypłaty stawki z umowy nie wolno użyć, więc program odmawia, nie zgaduje.
    if not certyfikat_uwzgledniany:
        raise _brak_certyfikatu()
    umowa = r.dana("stawka_umowy", "Stawka z umowy międzynarodowej", stawka_umowy, Jednostka.ULAMEK)
    return r.mniejsza("stawka", "Stawka podatku", ustawowa, umowa, przepisy=_PODSTAWY_STAWKI)


def _nadwyzka_ponad_prog(
    r: Rachunek, d: DaneDywidendyNierezydenta, podstawa: Kwota, stawka: Kwota, ustawowa: Kwota,
) -> Kwota:
    # Próg dotyczy tylko wypłat z obniżoną stawką, których opinia ani oświadczenie nie wyłączają.
    obnizona = r.porownaj(
        "stawka_nizsza", "Stawka niższa od ustawowej", stawka, Relacja.MNIEJSZE, ustawowa, przepisy=(PIT_30A_1_4,),
    )
    if d.opinia_lub_oswiadczenie or not obnizona:
        return r.zero("nadwyzka", "Nadwyżka ponad próg", "Próg nie dotyczy tej wypłaty.", (PIT_41_12,))
    wczesniej = r.dana("wyplacono_wczesniej", "Wypłacono wcześniej w roku", d.wyplacono_wczesniej, Jednostka.ZL)
    prog = r.przepis("place.dywidenda_prog_nierezydenta")
    razem = r.suma("razem", "Wypłaty w roku z tą kwotą", wczesniej, podstawa)
    przekroczony = r.porownaj("ponad_prog", "Wypłaty ponad próg", razem, Relacja.WIEKSZE, prog, przepisy=(PIT_41_12,))
    if not przekroczony:
        return r.zero("nadwyzka", "Nadwyżka ponad próg", "Wypłaty w roku nie przekraczają progu.", (PIT_41_12,))
    if d.powiazany is None:
        raise _brak_powiazania()
    if not d.powiazany:
        return r.zero("nadwyzka", "Nadwyżka ponad próg", "Wspólnik nie jest podmiotem powiązanym.", (PIT_41_12,))
    ponad = r.roznica("ponad_prog", "Wypłaty ponad próg", razem, prog, przepisy=(PIT_41_12,))
    return r.mniejsza("nadwyzka", "Nadwyżka ponad próg", podstawa, ponad, przepisy=(PIT_41_12,))


def _brak_certyfikatu() -> Odmowa:
    return Odmowa(
        "place.brak_certyfikatu",
        "Stawka z umowy międzynarodowej wymaga certyfikatu rezydencji ważnego w dniu wypłaty.",
        "Wpisz certyfikat albo usuń stawkę, wtedy podatek liczy się według ustawy.",
        pole="stawka_umowy",
    )


def _brak_powiazania() -> Odmowa:
    return Odmowa(
        "place.dywidenda_brak_powiazania",
        "Wypłaty dla tego wspólnika przekraczają w tym roku 2 000 000 zł, "
        "więc trzeba wiedzieć, czy jest podmiotem powiązanym.",
        "Odpowiedz tak albo nie.",
        pole="powiazany",
    )


WYBOR_RYCZALTU_NIEREZYDENTA: Wybor[DaneRyczaltuNierezydenta] = Wybor(
    klucz="place.ryczalt_nierezydenta",
    od=OD_RYCZALT,
    wiersze=(Wiersz(gdy=Gdy(), regula=ryczalt_nierezydenta, okno=Okno(OD_RYCZALT, None)),),
)

WYBOR_DYWIDENDY_NIEREZYDENTA: Wybor[DaneDywidendyNierezydenta] = Wybor(
    klucz="place.dywidenda_nierezydenta",
    od=OD_DYWIDENDA,
    wiersze=(Wiersz(gdy=Gdy(), regula=dywidenda_nierezydenta, okno=Okno(OD_DYWIDENDA, None)),),
)
