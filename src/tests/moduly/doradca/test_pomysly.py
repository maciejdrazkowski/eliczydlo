"""„Sprawdź pomysł”: lista, szczegóły i karty firmy. Wartości oczekiwane są z przykładów 3.1 do 3.24.

Przykłady z prawdziwymi kodami G133, G134 i innymi czekają na dane sposobów (N15-3-4 do N15-3-9). Tu katalog
z próbnych sposobów i próbnych kart daje te same reguły, a nazwy kodów są tylko etykietami przykładów.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import karty, sposoby
from eliczydlo.moduly.doradca.dane_karty import Karta, RodzajLiczenia
from eliczydlo.moduly.doradca.dane_pomysly import (
    CzescPomyslu,
    PokazPomysl,
    PokazPomysly,
    SzczegolyPomyslu,
    WynikPomyslow,
)
from eliczydlo.moduly.doradca.dane_sposoby import Zakladka
from eliczydlo.moduly.doradca.sposoby import wczytaj
from eliczydlo.moduly.doradca.usluga import pomysl, pomysly
from eliczydlo.moduly.doradca.usluga_pomysly import ZDANIE_PUSTO, karty_firmy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Wartosc
from eliczydlo.silnik.wybor import Gdy

DZIEN = date(2027, 1, 2)
STAN_PRAWNY = date(2027, 1, 2)
SHA = "sha-probny"
PODSTAWA = '{ eli = "DU/1992/86", jednostka = "art. 18eb ust. 1", cytat = "Próbny przepis.", sha256 = ["sha-probny"] }'
ZDANIE_INNYCH = "Ten pomysł jest w spisie, ale nie dotyczy Twojej firmy. Wybierz „Pokaż wszystkie”."
ZDANIE_FORMA = "Nie znamy formy firmy na ten dzień, więc pokazujemy wszystkie sposoby."
KWOTA_KARTA = "Kwotę dla Twojej firmy pokazuje karta."
JDG_SKALA_KPIR = (Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)


class _Przepisy:
    # Fikcyjne wartości: płaca minimalna zmienia się między latami, limit internetu nie.
    stan_prawny = STAN_PRAWNY

    def __init__(self) -> None:
        okno_2026 = Okno(od=date(2026, 1, 1), do=date(2026, 12, 31))
        okno_2027 = Okno(od=date(2027, 1, 1), do=date(2027, 12, 31))
        self._wartosci: dict[str, tuple[Wartosc, ...]] = {
            "rdzen.minimalne_wynagrodzenie": (
                Wartosc(
                    "rdzen.minimalne_wynagrodzenie",
                    "Minimalne wynagrodzenie za pracę",
                    Decimal("4806"),
                    Jednostka.ZL,
                    okno_2026,
                    (),
                ),
                Wartosc(
                    "rdzen.minimalne_wynagrodzenie",
                    "Minimalne wynagrodzenie za pracę",
                    Decimal("4950"),
                    Jednostka.ZL,
                    okno_2027,
                    (),
                ),
            ),
            "pit.internet_limit": (
                Wartosc("pit.internet_limit", "Limit", Decimal("760"), Jednostka.ZL, okno_2026, ()),
                Wartosc("pit.internet_limit", "Limit", Decimal("760"), Jednostka.ZL, okno_2027, ()),
            ),
        }

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in self._wartosci.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.nie_obowiazuje", "Nie znamy wartości na ten dzień.", "Sprawdź przepis.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        return Brzmienie(
            podstawa=podstawa,
            jednostka=podstawa.jednostka,
            tresc="",
            eli_tekstu=podstawa.eli,
            stan_prawny=dzien,
            sha256=SHA,
        )


PRZEPISY = _Przepisy()


def _firma(
    forma: Forma,
    ksiega: Ksiega,
    opodatkowanie: Opodatkowanie,
    vat: StatusVat = StatusVat.CZYNNY,
    wspolnicy: tuple[Wspolnik, ...] = (),
    do: date = date(2100, 12, 31),
) -> Firma:
    okres = OkresCech(Okno(od=date(2000, 1, 1), do=do), Cechy(forma, ksiega, opodatkowanie, vat))
    return Firma(id="F1", nazwa="Firma próbna", okresy=(okres,), wspolnicy=wspolnicy)


def _k(firma: Firma, przepisy: _Przepisy = PRZEPISY, dzis: date = DZIEN) -> Kontekst:
    return cast(
        Kontekst,
        SimpleNamespace(przepisy=przepisy, firma=firma, zegar=SimpleNamespace(dzis=lambda: dzis)),
    )


def _sposob(
    kod: str,
    nazwa: str,
    werdykt: str = "DZIALA",
    *,
    dotyczy: str = "[]",
    koniec: str = "KALENDARZ",
    sprawdzono: str = "2027-12-31",
    kroki: str = '["Zrób pierwszy krok.", "Zrób drugi krok."]',
    extra: tuple[str, ...] = (),
) -> str:
    # Każdy sposób z pełnym zestawem pól, żeby próbny katalog przechodził ten sam odczyt co prawdziwy.
    linie = [
        f"[{kod}]",
        f'nazwa = "{nazwa}"',
        f'werdykt = "{werdykt}"',
        f"dotyczy = {dotyczy}",
        'dotyczy_opis = "Opis, dla kogo."',
        'zdanie = "Zdanie dla użytkownika."',
        'warunki = ["Masz fakturę."]',
        f"kroki = {kroki}",
        f"podstawa = [{PODSTAWA}]",
        f"sprawdzono = {sprawdzono}",
        f'koniec_wedlug = "{koniec}"',
        *extra,
    ]
    return "\n".join(linie)


def _katalog(monkeypatch: pytest.MonkeyPatch, *bloki: str) -> None:
    sposoby_ = wczytaj("\n\n".join(bloki), "probne.toml")
    monkeypatch.setattr(sposoby, "katalog", lambda: tuple(sorted(sposoby_, key=lambda s: s.kod)))


def _karty(monkeypatch: pytest.MonkeyPatch, *pokazywane: Karta) -> None:
    monkeypatch.setattr(karty, "katalog", lambda: tuple(sorted(pokazywane, key=lambda k: k.kod)))


def _cit(monkeypatch: pytest.MonkeyPatch, rok: Okres | None) -> None:
    # Prawdziwy rok podatkowy czyta bazę firmy, więc test podaje jego wynik wprost.
    def fake(k: Kontekst, dzien: date) -> Okres:
        if rok is None:
            raise Odmowa("cit.brak_profilu", "Nie ma ustawień CIT na ten dzień.", "Zapisz status podatnika.")
        return rok

    monkeypatch.setattr(cit_usluga, "rok_podatkowy", fake)


def _lista(
    firma: Firma,
    *,
    szukaj: str = "",
    zakladka: Zakladka | None = None,
    wszystkie: bool = False,
    dzien: date = DZIEN,
) -> WynikPomyslow:
    return pomysly(_k(firma), PokazPomysly(szukaj=szukaj, zakladka=zakladka, wszystkie=wszystkie, dzien=dzien))


def _kody(wynik: WynikPomyslow) -> tuple[str, ...]:
    return tuple(w.kod for w in wynik.wiersze)


def _szczegoly(firma: Firma, kod: str, dzien: date = DZIEN, przepisy: _Przepisy = PRZEPISY) -> SzczegolyPomyslu:
    return pomysl(_k(firma, przepisy), PokazPomysl(kod=kod, dzien=dzien))


def _czesc(szczegoly: SzczegolyPomyslu, tytul: str) -> CzescPomyslu | None:
    return next((c for c in szczegoly.czesci if c.tytul == tytul), None)


def _katalog_glowny(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G133",
            "Okulary jako koszt firmy",
            "DZIALA",
            dotyczy='[{ forma = ["JDG"], ksiega = ["KPIR"], opodatkowanie = ["SKALA"] }]',
        ),
        _sposob(
            "G134",
            "Okulary dla pracownika",
            "NIE_OPLACA_SIE",
            dotyczy='[{ forma = ["JDG"], ksiega = ["KPIR"], opodatkowanie = ["SKALA"] }]',
            sprawdzono="2027-06-30",
            extra=(
                'za = [{ zrodlo = "III SA/Wa 1128/24", teza = "Okulary to koszt firmy." }]',
                'przeciw = [{ zrodlo = "II FSK 1451/23", teza = "Okulary to koszt prywatny." }]',
            ),
        ),
        _sposob("G082", "Darowizna na uczelnię", "NIE_OPLACA_SIE"),
        _sposob(
            "G177",
            "Ulga na internet",
            "DZIALA",
            dotyczy='[{ opodatkowanie = ["SKALA"] }]',
        ),
    )


# Przykład 3.1 do 3.5: szukanie po frazie, filtr formy i zdania o wyniku.


def test_przyklad_3_01_jdg_skala_okulary_obie_zakladki(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="okulary")
    assert _kody(w) == ("G133", "G134")
    assert [x.zakladka for x in w.wiersze] == [Zakladka.MOZNA, Zakladka.UWAZAJ]
    assert (w.ile_mozna, w.ile_uwazaj, w.ile_innych) == (1, 1, 0)
    assert w.zdanie == ""


@pytest.mark.parametrize("szukaj", ["OKULARY", "okùlary"])
def test_przyklad_3_04_fraza_bez_wielkosci_liter_i_ogonkow(monkeypatch: pytest.MonkeyPatch, szukaj: str) -> None:
    _katalog_glowny(monkeypatch)
    assert _kody(_lista(_firma(*JDG_SKALA_KPIR), szukaj=szukaj)) == ("G133", "G134")


def test_przyklad_3_02_jdg_ryczalt_odrzuca_skale(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), szukaj="okulary")
    assert w.wiersze == ()
    assert w.ile_innych == 2
    assert w.zdanie == ZDANIE_INNYCH


def test_przyklad_3_03_wszystkie_pokazuje_odrzucone(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), szukaj="okulary", wszystkie=True)
    assert _kody(w) == ("G133", "G134")
    assert w.ile_innych == 0


def test_przyklad_3_05_brak_trafienia_zdanie_o_pustym_spisie(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="qwerty")
    assert w.wiersze == ()
    assert w.zdanie == "Nie mamy tego pomysłu w spisie. To nie znaczy, że wolno."
    assert w.zdanie == ZDANIE_PUSTO
    assert w.sprawdzono_od is None


def test_przyklad_3_06_zakladka_mozna_a_pomysl_w_uwazaj(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="Darowizna na uczelnię", zakladka=Zakladka.MOZNA)
    assert w.wiersze == ()
    assert w.zdanie == "Ten pomysł jest w zakładce Uważaj."


def test_przyklad_3_07_zakladka_uwazaj_a_pomysl_w_mozna(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob("G133", "Okulary jako koszt firmy", "DZIALA", dotyczy='[{ forma = ["SPOLKA_ZOO"] }]'),
    )
    firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    w = _lista(firma, szukaj="okulary", zakladka=Zakladka.UWAZAJ)
    assert w.wiersze == ()
    assert w.zdanie == "Ten pomysł jest w zakładce Można."


# Przykład 3.8 do 3.12: forma firmy, wspólnicy i brak cech.


def test_przyklad_3_08_liniowy_odrzuca_skale(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY), szukaj="Ulga na internet")
    assert w.wiersze == ()
    assert w.ile_innych == 1
    assert w.zdanie == ZDANIE_INNYCH


def test_przyklad_3_09_spolka_cywilna_pasuje_pierwszy_wspolnik(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    wspolnicy = (
        Wspolnik("W1", "Ala", 1, 2, Opodatkowanie.SKALA, Okno(od=date(2000, 1, 1), do=date(2100, 12, 31))),
        Wspolnik("W2", "Ola", 1, 2, Opodatkowanie.LINIOWY, Okno(od=date(2000, 1, 1), do=date(2100, 12, 31))),
    )
    firma = _firma(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, wspolnicy=wspolnicy)
    assert _kody(_lista(firma, szukaj="Ulga na internet")) == ("G177",)


def test_przyklad_3_10_spolka_cywilna_bez_wspolnikow(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    firma = _firma(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW)
    assert _kody(_lista(firma, szukaj="Ulga na internet")) == ("G177",)


def test_przyklad_3_11_spolka_zoo_na_cit_i_estonskim(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob("G133", "Okulary jako koszt firmy", "DZIALA", dotyczy='[{ forma = ["SPOLKA_ZOO"] }]'),
    )
    for opodatkowanie in (Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI):
        firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie)
        assert _kody(_lista(firma, szukaj="okulary")) == ("G133",)


def test_przyklad_3_12_brak_cech_pokazuje_wszystkie(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    # Okres firmy kończy się w 2020 r., więc na 2027 r. nie ma cech.
    firma = _firma(*JDG_SKALA_KPIR, do=date(2020, 12, 31))
    w = _lista(firma, szukaj="okulary")
    assert _kody(w) == ("G133", "G134")
    assert w.forma_nieznana is True
    assert w.zdanie == ZDANIE_FORMA


# Przykład 3.13 do 3.15: koniec według roku podatkowego CIT.


def test_przyklad_3_13_cit_rok_przejsciowy_koniec_30_06_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G330",
            "Wydatek spółki na CIT",
            "DZIALA",
            dotyczy='[{ forma = ["SPOLKA_ZOO"] }]',
            koniec="ROK_PODATKOWY_CIT",
            extra=(
                "obowiazuje_do = 2027-06-30",
                'po_koncu = "Koszty z tego okresu odliczysz w zeznaniu za rok, w którym je poniosłeś."',
            ),
        ),
    )
    _cit(monkeypatch, Okres(od=date(2026, 7, 1), do=date(2027, 6, 30)))
    firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)

    przed = _lista(firma, szukaj="Wydatek", dzien=date(2027, 6, 30))
    assert przed.wiersze[0].zakladka is Zakladka.MOZNA
    assert przed.wiersze[0].komunikat == ""

    po = _lista(firma, szukaj="Wydatek", dzien=date(2027, 7, 1))
    assert po.wiersze[0].zakladka is Zakladka.UWAZAJ
    assert po.wiersze[0].komunikat == (
        "Działało do 30.06.2027. Koszty z tego okresu odliczysz w zeznaniu za rok, w którym je poniosłeś."
    )


def test_przyklad_3_14_cit_rok_kalendarzowy_koniec_31_12_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G330",
            "Wydatek spółki na CIT",
            "DZIALA",
            dotyczy='[{ forma = ["SPOLKA_ZOO"] }]',
            koniec="ROK_PODATKOWY_CIT",
            extra=(
                "obowiazuje_do = 2026-12-31",
                'po_koncu = "Koszty z tego okresu odliczysz w zeznaniu za rok, w którym je poniosłeś."',
            ),
        ),
    )
    _cit(monkeypatch, Okres(od=date(2026, 1, 1), do=date(2026, 12, 31)))
    firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    w = _lista(firma, szukaj="Wydatek", dzien=date(2027, 1, 1))
    assert w.wiersze[0].zakladka is Zakladka.UWAZAJ
    assert w.wiersze[0].komunikat.startswith("Działało do 31.12.2026.")


def test_przyklad_3_15_cit_odmawia_koniec_z_obowiazuje_do(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G330",
            "Wydatek spółki na CIT",
            "DZIALA",
            dotyczy='[{ forma = ["SPOLKA_ZOO"] }]',
            koniec="ROK_PODATKOWY_CIT",
            extra=("obowiazuje_do = 2026-12-31",),
        ),
    )
    _cit(monkeypatch, None)
    firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    w = _lista(firma, szukaj="Wydatek", dzien=date(2027, 1, 1))
    assert w.wiersze[0].komunikat == "Działało do 31.12.2026."


# Przykład 3.16 do 3.20: kwoty w „Ile daje”.

PLACA_EXTRA = (
    'ile_daje = "Minimalna płaca to {placa}."',
    'wartosc = [{ nazwa = "placa", klucz = "rdzen.minimalne_wynagrodzenie" }]',
    'przyklad = { dzien = 2026-12-31, klucze = [{ klucz = "rdzen.minimalne_wynagrodzenie" }] }',
)


def _katalog_placy(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob("G140", "Płaca minimalna w firmie", "DZIALA", sprawdzono="2027-12-31", extra=PLACA_EXTRA),
    )


def _ile_daje(szczegoly: SzczegolyPomyslu) -> str:
    czesc = _czesc(szczegoly, "Ile daje")
    assert czesc is not None
    return czesc.pozycje[0].tekst


def test_przyklad_3_16_zmieniona_kwota_przy_pytaniu_po_roku(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_placy(monkeypatch)
    szczegoly = _szczegoly(_firma(*JDG_SKALA_KPIR), "G140", dzien=date(2027, 1, 15))
    assert _ile_daje(szczegoly) == (
        "Przykład liczono dla 2026 r. Od tego czasu zmieniła się kwota: Minimalne wynagrodzenie za pracę."
    )


def test_przyklad_3_17_ten_sam_dzien_bez_zmiany_kwoty(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_placy(monkeypatch)
    szczegoly = _szczegoly(_firma(*JDG_SKALA_KPIR), "G140", dzien=date(2026, 12, 31))
    assert _ile_daje(szczegoly).startswith("Przykład na 2026 r.: Minimalna płaca to ")


def test_przyklad_3_18_brak_kwoty_w_danych_sposob_widoczny(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G141",
            "Płaca bez przykładu",
            "DZIALA",
            sprawdzono="2027-12-31",
            extra=(
                'ile_daje = "Minimalna płaca to {placa}."',
                'wartosc = [{ nazwa = "placa", klucz = "rdzen.minimalne_wynagrodzenie" }]',
            ),
        ),
    )
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="Płaca", dzien=date(2028, 1, 1))
    assert _kody(w) == ("G141",)
    assert w.wiersze[0].zakladka is Zakladka.MOZNA
    szczegoly = _szczegoly(_firma(*JDG_SKALA_KPIR), "G141", dzien=date(2028, 1, 1))
    assert _ile_daje(szczegoly) == "Minimalna płaca to (tej kwoty program jeszcze nie zna)."


def test_przyklad_3_19_nieznany_kod_i_zrodla_za_przeciw(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    firma = _firma(*JDG_SKALA_KPIR)
    with pytest.raises(Odmowa) as blad:
        _szczegoly(firma, "G999")
    assert blad.value.kod == "doradca.pomysl_nieznany"
    assert blad.value.pole == "kod"

    szczegoly = _szczegoly(firma, "G134")
    przeciw = _czesc(szczegoly, "Przeciw")
    za = _czesc(szczegoly, "Za")
    assert przeciw is not None and za is not None
    assert przeciw.pozycje[0].zrodlo == "II FSK 1451/23"
    assert za.pozycje[0].zrodlo == "III SA/Wa 1128/24"


def test_przyklad_3_20_skala_cztery_kroki_i_przeliczenie(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G177",
            "Ulga na internet",
            "DZIALA",
            dotyczy='[{ opodatkowanie = ["SKALA"] }]',
            kroki='["Krok 1.", "Krok 2.", "Krok 3.", "Krok 4."]',
            sprawdzono="2027-12-31",
            extra=(
                'ile_daje = "Przy pełnych 760 zł wraca 91,20 zł (12%) albo 243,20 zł (32%) rocznie."',
                'przyklad = { dzien = 2026-12-31, klucze = [{ klucz = "pit.internet_limit" }] }',
            ),
        ),
    )
    # Sprawdzenie rachunku z opisu, nie z kodu programu.
    assert Decimal("760") * Decimal("0.12") == Decimal("91.20")
    assert Decimal("760") * Decimal("0.32") == Decimal("243.20")

    firma = _firma(*JDG_SKALA_KPIR)
    w = _lista(firma, szukaj="Ulga na internet", dzien=date(2027, 3, 15))
    assert w.wiersze[0].zakladka is Zakladka.MOZNA
    szczegoly = _szczegoly(firma, "G177", dzien=date(2027, 3, 15))
    kroki = _czesc(szczegoly, "Kroki")
    assert kroki is not None and len(kroki.pozycje) == 4
    assert _ile_daje(szczegoly) == (
        "Przykład na 2026 r.: Przy pełnych 760 zł wraca 91,20 zł (12%) albo 243,20 zł (32%) rocznie."
    )


# Przykład 3.21 do 3.22: karty firmy i odsyłacze.


def _karta_probna(kod: str, dotyczy: tuple[Gdy, ...], rodzaje: tuple[RodzajLiczenia, ...], wazna_do: date) -> Karta:
    baza = karty.wczytaj(
        (Path(__file__).resolve().parent / "karty_probne" / "T01.toml").read_text(encoding="utf-8"),
        "T01.toml",
    )
    liczenia = tuple(replace(baza.liczenia[0], rodzaj=rodzaj) for rodzaj in rodzaje)
    return replace(
        baza,
        kod=kod,
        tytul=f"Karta {kod}",
        skrot_listy=f"Karta {kod} skrót",
        dotyczy=dotyczy,
        liczenia=liczenia,
        sprawdzono=date(2026, 12, 31),
        wazna_do=wazna_do,
    )


def _karty_glowne() -> tuple[Karta, Karta]:
    jdg_i_spolka = (Gdy(forma=(Forma.JDG,)), Gdy(forma=(Forma.SPOLKA_CYWILNA,)))
    skala_i_liniowy = (Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)))
    i09 = _karta_probna("I09", jdg_i_spolka, (RodzajLiczenia.WZOR,), date(2027, 12, 31))
    n03 = _karta_probna("N03", skala_i_liniowy, (RodzajLiczenia.WZOR,), date(2027, 12, 31))
    return i09, n03


def _katalog_z_kartami(monkeypatch: pytest.MonkeyPatch, *kody_kart: str) -> None:
    lista_kart = ", ".join(kody_kart)
    _katalog(
        monkeypatch,
        _sposob("G330", "Wydatek z kartami", "DZIALA", extra=(f"karty = [{lista_kart}]",)),
    )


def test_przyklad_3_21_karty_zalezne_od_formy(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_z_kartami(monkeypatch, '"I09"', '"N03"')
    _karty(monkeypatch, *_karty_glowne())

    spolka_zoo = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    szczegoly = _szczegoly(spolka_zoo, "G330")
    assert szczegoly.karty == ()
    assert _czesc(szczegoly, "Ile daje") is None

    jdg_skala = _firma(*JDG_SKALA_KPIR)
    szczegoly = _szczegoly(jdg_skala, "G330")
    assert [k.kod for k in szczegoly.karty] == ["I09", "N03"]
    assert szczegoly.karty[0].adres == "/doradca/karta?kod=I09"
    assert _czesc(szczegoly, "Ile daje") is None


def test_przyklad_3_22_karta_bez_kwoty_i_karta_po_terminie(monkeypatch: pytest.MonkeyPatch) -> None:
    wszystkie = (Gdy(forma=(Forma.JDG,)),)
    karta_a = _karta_probna("A01", wszystkie, (RodzajLiczenia.WZOR, RodzajLiczenia.TERMIN), date(2027, 12, 31))
    karta_b = _karta_probna("B01", wszystkie, (RodzajLiczenia.ODSETKI,), date(2026, 6, 30))
    _katalog_z_kartami(monkeypatch, '"A01"', '"B01"')
    _karty(monkeypatch, karta_a, karta_b)

    szczegoly = _szczegoly(_firma(*JDG_SKALA_KPIR), "G330")
    # Karta A nie liczy kwoty, więc odsyłacz nie ma zdania o kwocie; karta B jest już po swoim terminie.
    assert [k.kod for k in szczegoly.karty] == ["A01"]
    assert all(KWOTA_KARTA not in p.tekst for c in szczegoly.czesci for p in c.pozycje)


def test_przyklad_3_22_karta_z_odsetkami_pokazuje_zdanie_o_kwocie(monkeypatch: pytest.MonkeyPatch) -> None:
    wszystkie = (Gdy(forma=(Forma.JDG,)),)
    karta_b = _karta_probna("B01", wszystkie, (RodzajLiczenia.ODSETKI,), date(2027, 12, 31))
    _katalog_z_kartami(monkeypatch, '"B01"')
    _karty(monkeypatch, karta_b)

    szczegoly = _szczegoly(_firma(*JDG_SKALA_KPIR), "G330")
    assert [k.kod for k in szczegoly.karty] == ["B01"]
    assert KWOTA_KARTA in [p.tekst for c in szczegoly.czesci for p in c.pozycje]


def test_karty_firmy_nie_daja_odsylacza_do_karty_po_terminie(monkeypatch: pytest.MonkeyPatch) -> None:
    wszystkie = (Gdy(forma=(Forma.JDG,)),)
    karta_b = _karta_probna("B01", wszystkie, (RodzajLiczenia.ODSETKI,), date(2026, 6, 30))
    _karty(monkeypatch, karta_b)
    assert karty_firmy(_k(_firma(*JDG_SKALA_KPIR)), ("B01",), DZIEN) == ()


def test_karty_firmy_bez_cech_zostaja_wszystkie_wazne(monkeypatch: pytest.MonkeyPatch) -> None:
    wszystkie = (Gdy(forma=(Forma.JDG,)),)
    karta_a = _karta_probna("A01", wszystkie, (RodzajLiczenia.WZOR,), date(2027, 12, 31))
    _karty(monkeypatch, karta_a)
    firma_bez_cech = _firma(*JDG_SKALA_KPIR, do=date(2020, 12, 31))
    wynik = karty_firmy(_k(firma_bez_cech), ("A01",), DZIEN)
    assert [k.kod for k in wynik] == ["A01"]
    assert wynik[0].nazwa == "Karta A01 skrót"
    assert wynik[0].tytul_karty == "Karta A01"


# Przykład 3.23 do 3.24: koniec kalendarzowy z częścią do zrobienia i VAT.


def test_przyklad_3_23_koniec_z_krokiem_pieciem_po_koncu(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob(
            "G056",
            "Sprawozdanie spółki CIT",
            "DZIALA",
            dotyczy='[{ forma = ["SPOLKA_ZOO"] }]',
            kroki='["Krok 1.", "Krok 2.", "Krok 3.", "Krok 4.", "Krok 5."]',
            extra=(
                "obowiazuje_do = 2026-12-31",
                'po_koncu = "Sprawozdanie możesz sporządzić i przekazać Szefowi KAS do 31.01.2027."',
                "kroki_po_koncu = [5]",
            ),
        ),
    )
    _cit(monkeypatch, Okres(od=date(2026, 7, 1), do=date(2027, 6, 30)))
    firma = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)

    w = _lista(firma, szukaj="Sprawozdanie", dzien=date(2026, 12, 31))
    assert w.wiersze[0].zakladka is Zakladka.MOZNA

    po = _szczegoly(firma, "G056", dzien=date(2027, 1, 1))
    assert po.komunikat == (
        "Działało do 31.12.2026. Sprawozdanie możesz sporządzić i przekazać Szefowi KAS do 31.01.2027."
    )
    kroki = _czesc(po, "Kroki")
    assert kroki is not None
    assert [p.tekst for p in kroki.pozycje] == ["Krok 5."]


def test_przyklad_3_24_vat_czynny_i_zwolniony(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob("G900", "Sposób tylko dla czynnych", "DZIALA", dotyczy='[{ vat = ["CZYNNY"] }]'),
    )
    czynna = _firma(*JDG_SKALA_KPIR, vat=StatusVat.CZYNNY)
    zwolniona = _firma(*JDG_SKALA_KPIR, vat=StatusVat.ZWOLNIONY)

    w = _lista(czynna, szukaj="Sposób")
    assert _kody(w) == ("G900",)
    assert w.ile_innych == 0

    w = _lista(zwolniona, szukaj="Sposób")
    assert w.wiersze == ()
    assert w.ile_innych == 1


# Akceptacja: pomysł dozwolony, zakazany i taki, którego program nie umie ocenić.


def test_akceptacja_pomysl_dozwolony_zakazany_i_nieoceniony(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog(
        monkeypatch,
        _sposob("G501", "Pomysł dozwolony", "DZIALA"),
        _sposob("G502", "Pomysł zakazany", "NIELEGALNE", kroki="[]"),
        _sposob("G503", "Pomysł nieustalony", "NIEUSTALONE"),
        _sposob("G504", "Pomysł wstrzymany", "DZIALA", extra=('wstrzymane = "Nie umiemy tego ocenić."',)),
    )
    firma = _firma(*JDG_SKALA_KPIR)

    dozwolony = _szczegoly(firma, "G501")
    assert dozwolony.etykieta == "Działa"
    assert dozwolony.komunikat == ""

    zakazany = _szczegoly(firma, "G502")
    assert zakazany.etykieta == "Nielegalne"
    assert _czesc(zakazany, "Kroki") is None

    nieoceniony = _szczegoly(firma, "G503")
    assert nieoceniony.etykieta == "Nieustalone"

    wstrzymany = _szczegoly(firma, "G504")
    assert wstrzymany.etykieta == "Do sprawdzenia"
    assert wstrzymany.komunikat == "Nie umiemy tego ocenić."
    w = _lista(firma, szukaj="Pomysł", zakladka=Zakladka.UWAZAJ)
    assert {x.kod for x in w.wiersze} == {"G502", "G503", "G504"}


def test_uwagi_listy_to_zdanie_o_wyniku(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="qwerty")
    assert w.uwagi == (ZDANIE_PUSTO,)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="okulary")
    assert w.uwagi == ()


def test_sprawdzono_od_to_najstarsze_sprawdzenie_z_wierszy(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="okulary")
    assert w.sprawdzono_od == date(2027, 6, 30)


def test_pomysly_bez_dnia_bierze_dzis_z_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    polecenie = PokazPomysly(szukaj="okulary", zakladka=None, wszystkie=False, dzien=None)
    wynik = pomysly(_k(_firma(*JDG_SKALA_KPIR)), polecenie)
    assert _kody(wynik) == ("G133", "G134")
    assert wynik.zastrzezenie.endswith("Stan prawny jest na 02.01.2027. Decyzję podejmuje użytkownik.")


def test_pomysl_bez_dnia_odmawia_dla_nieznanego_kodu(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    with pytest.raises(Odmowa) as blad:
        pomysl(_k(_firma(*JDG_SKALA_KPIR)), PokazPomysl(kod="G999", dzien=None))
    assert blad.value.kod == "doradca.pomysl_nieznany"


def test_zakladka_wybrana_zwraca_tylko_jej_wiersze(monkeypatch: pytest.MonkeyPatch) -> None:
    _katalog_glowny(monkeypatch)
    w = _lista(_firma(*JDG_SKALA_KPIR), szukaj="okulary", zakladka=Zakladka.MOZNA)
    assert _kody(w) == ("G133",)
    # Liczby idą po frazie i filtrze, więc druga zakładka nadal się liczy.
    assert (w.ile_mozna, w.ile_uwazaj) == (1, 1)
    assert w.zdanie == ""
