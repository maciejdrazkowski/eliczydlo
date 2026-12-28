"""Testy `jpk.podglad` — podgląd i kontrola pliku JPK_V7M(3) oraz UPO z samego pliku.

Trzy tezy:

1. **Plik zgodny nie ma rozbieżności.** Plik wygenerowany przez program z
   fikcyjnych rejestrów (ręcznie policzone kwoty niżej) i plik pisany ręcznie
   w XML dają pustą listę rozbieżności; FP jest liczony w wierszach, a nie
   w deklaracji.
2. **Jedna celowo zła suma to nazwane rozbieżności.** Każdy przypadek
   parametryczny psuje JEDNĄ liczbę i oczekuje zdań tylko o tym polu i o
   polach, które z niego wynikają (P_37, P_38 i P_48 są sumą pól P_ z pliku);
   nic więcej nie czerwienieje.
3. **Cudzy plik bywa nie-JPK i nie-UPO.** Odmowa to `VatJpkError` z kodem
   `jpk.podglad_nie_jpk` albo `jpk.podglad_nie_upo`, z nazwą pliku, nigdy
   traceback z `lxml`.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import podglad
from eliczydlo.jpk import v7m
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.test_jpk_v7m import _KOD_URZEDU_TESTOWY, _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

_OKRES = "2026-10"
_NS = "http://crd.gov.pl/wzor/2025/12/19/14090/"

_SZABLON = """<?xml version="1.0" encoding="UTF-8"?>
<JPK xmlns="{ns}">
  <Naglowek>
    <KodFormularza kodSystemowy="JPK_V7M (3)" wersjaSchemy="1-0E">JPK_VAT</KodFormularza>
    <WariantFormularza>3</WariantFormularza>
    <DataWytworzeniaJPK>2026-11-20T08:00:00Z</DataWytworzeniaJPK>
    <NazwaSystemu>Eliczydlo</NazwaSystemu>
    <CelZlozenia poz="P_7">1</CelZlozenia>
    <KodUrzedu>0202</KodUrzedu>
    <Rok>2026</Rok>
    <Miesiac>10</Miesiac>
  </Naglowek>
  <Podmiot1 rola="Podatnik">
    <OsobaFizyczna>
      <NIP>1122003017</NIP>
      <ImiePierwsze>Jan</ImiePierwsze>
      <Nazwisko>Kowalski</Nazwisko>
      <DataUrodzenia>1990-01-01</DataUrodzenia>
      <Email>test@example.com</Email>
    </OsobaFizyczna>
  </Podmiot1>
  <Deklaracja>
    <Naglowek>
      <KodFormularzaDekl kodSystemowy="VAT-7 (23)" kodPodatku="VAT" rodzajZobowiazania="Z" wersjaSchemy="1-0E">VAT-7</KodFormularzaDekl>
      <WariantFormularzaDekl>23</WariantFormularzaDekl>
    </Naglowek>
    <PozycjeSzczegolowe>
{pola}
    </PozycjeSzczegolowe>
    <Pouczenia>1</Pouczenia>
  </Deklaracja>
  <Ewidencja>
{sprzedaz}
    <SprzedazCtrl>
      <LiczbaWierszySprzedazy>{liczba_spr}</LiczbaWierszySprzedazy>
      <PodatekNalezny>{podatek_nalezny}</PodatekNalezny>
    </SprzedazCtrl>
{zakup}
    <ZakupCtrl>
      <LiczbaWierszyZakupow>{liczba_zak}</LiczbaWierszyZakupow>
      <PodatekNaliczony>{podatek_naliczony}</PodatekNaliczony>
    </ZakupCtrl>
  </Ewidencja>
</JPK>
"""


def _pola(pola: dict[str, str | None]) -> str:
    # None oznacza pole opcjonalne nieobecne w pliku (elementu nie ma).
    return "\n".join(f"      <{k}>{v}</{k}>" for k, v in pola.items() if v is not None)


def _wiersz_sprzedaz(lp: int, kolumny: dict[str, str], *, fp: bool = False) -> str:
    typ = "\n      <TypDokumentu>FP</TypDokumentu>" if fp else ""
    k = "\n".join(f"      <{nazwa}>{v}</{nazwa}>" for nazwa, v in kolumny.items())
    return (
        f"    <SprzedazWiersz>\n      <LpSprzedazy>{lp}</LpSprzedazy>\n"
        f"      <NrKontrahenta>2222222222</NrKontrahenta>\n      <NazwaKontrahenta>Nabywca</NazwaKontrahenta>\n"
        f"      <DowodSprzedazy>F/{lp}</DowodSprzedazy>\n      <DataWystawienia>2026-10-0{lp}</DataWystawienia>\n"
        f"      <DataSprzedazy>2026-10-0{lp}</DataSprzedazy>{typ}\n      {k}\n    </SprzedazWiersz>"
    )


def _wiersz_zakup(lp: int, kolumny: dict[str, str]) -> str:
    k = "\n".join(f"      <{nazwa}>{v}</{nazwa}>" for nazwa, v in kolumny.items())
    return (
        f"    <ZakupWiersz>\n      <LpZakupu>{lp}</LpZakupu>\n      <NazwaDostawcy>Dostawca</NazwaDostawcy>\n"
        f"      <DowodZakupu>FZ/{lp}</DowodZakupu>\n      <DataWystawienia>2026-10-0{lp}</DataWystawienia>\n"
        f"      <DataZakupu>2026-10-0{lp}</DataZakupu>\n      {k}\n    </ZakupWiersz>"
    )


def _jpk(
    *,
    pola: dict[str, str | None] | None = None,
    sprzedaz: list[str] | None = None,
    zakup: list[str] | None = None,
    liczba_spr: int | None = None,
    liczba_zak: int | None = None,
    podatek_nalezny: str | None = None,
    podatek_naliczony: str | None = None,
) -> bytes:
    """Plik pisany ręcznie z wierszy i pól podanych wprost. Brakujące pola
    i sumy kontrolne są liczone z tych wierszy NIEZALEŻNIE od kodu pod
    testem (proste sumowanie tekstu i zaokrąglenie w połowie w górę), a
    faktury FP są pomijane jak w deklaracji. Wartość podana wprost wygrywa,
    więc psucie jednej liczby nie psuje pozostałych."""
    sprzedaz = sprzedaz or []
    zakup = zakup or []

    def zl(kwota: Decimal) -> str:
        calosc = int(kwota)
        if kwota - calosc >= Decimal("0.5"):
            calosc += 1
        return str(calosc)

    def suma(kod: str, wiersze: list[str], *, bez_fp: bool = False) -> Decimal:
        calosc = Decimal("0")
        for wiersz in wiersze:
            if bez_fp and "<TypDokumentu>FP</TypDokumentu>" in wiersz:
                continue
            for nazwa, v in _kolumny(wiersz).items():
                if nazwa == kod:
                    calosc += Decimal(v)
        return calosc

    pola = dict(pola or {})
    for kod in ("P_10", "P_13", "P_15", "P_17", "P_19", "P_16", "P_18", "P_20"):
        if kod not in pola:
            pola[kod] = zl(suma(f"K_{kod[2:]}", sprzedaz, bez_fp=True))
    for kod in ("P_40", "P_42", "P_41", "P_43"):
        if kod not in pola:
            pola[kod] = zl(suma(f"K_{kod[2:]}", zakup))
    def wartosc(kod: str) -> Decimal:
        return Decimal("0") if pola.get(kod) is None else Decimal(pola[kod])

    if "P_37" not in pola:
        pola["P_37"] = zl(sum((wartosc(k) for k in ("P_10", "P_13", "P_15", "P_17", "P_19")), Decimal("0")))
    if "P_38" not in pola:
        pola["P_38"] = zl(sum((wartosc(k) for k in ("P_16", "P_18", "P_20")), Decimal("0")))
    if "P_48" not in pola:
        pola["P_48"] = zl(wartosc("P_41") + wartosc("P_43"))
    if "P_51" not in pola:
        pola["P_51"] = str(max(wartosc("P_38") - wartosc("P_48"), Decimal("0")))
    if podatek_nalezny is None:
        podatek_nalezny = str(
            suma("K_20", sprzedaz, bez_fp=True) - suma("K_36", sprzedaz, bez_fp=True) - suma("K_360", sprzedaz, bez_fp=True)
        )
    if podatek_naliczony is None:
        podatek_naliczony = str(suma("K_43", zakup))
    return _SZABLON.format(
        ns=_NS,
        pola=_pola(pola),
        sprzedaz="\n".join(sprzedaz),
        zakup="\n".join(zakup),
        liczba_spr=len(sprzedaz) if liczba_spr is None else liczba_spr,
        liczba_zak=len(zakup) if liczba_zak is None else liczba_zak,
        podatek_nalezny=podatek_nalezny,
        podatek_naliczony=podatek_naliczony,
    ).encode("utf-8")


def _kolumny(wiersz: str) -> dict[str, str]:
    root = etree.fromstring(f"<w>{wiersz}</w>".encode())
    return {
        etree.QName(e).localname: (e.text or "")
        for e in root.iter()
        if etree.QName(e).localname.startswith("K_")
    }


def _kody_rozbieznosci(wynik: podglad.PodgladJPK) -> tuple[str, ...]:
    """Kod pola albo elementu kontrolnego z każdego zdania rozbieżności."""
    return tuple(re.search(r"(?:^| \()([A-Za-z_0-9]+)\)?:", zdanie).group(1) for zdanie in wynik.rozbieznosci)


# Ręczny rachunek do pliku zgodnego (bez FP):
#   sprzedaż 10 000,00 netto @ 23% = 2 300,00 VAT (K_19/K_20)
#   sprzedaż zwolniona 5 000,00 (K_10)
#   zakup pozostały 1 000,00 netto, 230,00 VAT (K_42/K_43)
#   P_10 = 5000, P_19 = 10000, P_20 = 2300, P_37 = 15000, P_38 = 2300,
#   P_42 = 1000, P_43 = 230, P_48 = 230, P_51 = 2300 - 230 = 2070,
#   PodatekNalezny = 2300.00, PodatekNaliczony = 230.00, wierszy: 2 i 1.
_SPRZEDAZ_23 = _wiersz_sprzedaz(1, {"K_19": "10000.00", "K_20": "2300.00"})
_SPRZEDAZ_ZW = _wiersz_sprzedaz(2, {"K_10": "5000.00"})
_ZAKUP = _wiersz_zakup(1, {"K_42": "1000.00", "K_43": "230.00"})


def _pola_rekeczne() -> dict[str, str]:
    return {"P_10": "5000", "P_19": "10000", "P_20": "2300", "P_37": "15000", "P_38": "2300",
            "P_42": "1000", "P_43": "230", "P_48": "230", "P_51": "2070"}


def test_plik_receczny_zgodny_nie_ma_rozbieznosci():
    bajty = _jpk(
        pola=_pola_rekeczne(),
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    wynik = podglad.przejrz_jpk(bajty)
    assert wynik.rozbieznosci == ()
    assert wynik.zgodne is True
    assert wynik.liczba_wierszy_sprzedazy == 2
    assert wynik.liczba_wierszy_zakupow == 1
    assert wynik.liczba_fp == 0
    assert wynik.suma_netto_sprzedazy == Decimal("15000.00")
    assert wynik.suma_netto_zakupu == Decimal("1000.00")
    assert {k.kod: k.kwota for k in wynik.sumy_k} == {
        "K_10": Decimal("5000.00"), "K_19": Decimal("10000.00"), "K_20": Decimal("2300.00"),
        "K_42": Decimal("1000.00"), "K_43": Decimal("230.00"),
    }
    pola = {p.kod: p for p in wynik.deklaracja}
    assert pola["P_19"].wartosc == "10000"
    assert pola["P_19"].wyliczono == "10000"
    assert pola["P_19"].zgodne is True
    assert pola["P_37"].wyliczono == "15000"
    assert pola["P_48"].wyliczono == "230"
    # P_51 nie jest sprawdzane (broszura nie podaje wzoru), ale jest pokazane.
    assert pola["P_51"].wartosc == "2070"
    assert pola["P_51"].zgodne is None
    assert "23%" in pola["P_19"].nazwa
    # Nagłówek czytany z obu nagłówków i z podmiotu.
    naglowek = dict(wynik.naglowek)
    assert naglowek["Formularz"] == "JPK_VAT (kod systemowy JPK_V7M (3), schemat 1-0E)"
    assert naglowek["Cel złożenia (P_7)"] == "1 (złożenie)"
    assert naglowek["Formularz deklaracji"] == "VAT-7 (kod systemowy VAT-7 (23), schemat 1-0E)"
    assert naglowek["Miesiąc"] == "10"
    assert dict(wynik.podmiot)["NIP"] == "1122003017"

def test_namespace_innego_wzoru_i_naglowek_kwartalny_nie_przeszkadzaja():
    # Schemat zmienia przestrzeń nazw z wzorem; elementy są te same, więc
    # plik innego wzoru i nagłówek kwartalny (Kwartal, DataOd, DataDo)
    # czyta się tak samo.
    zwykly = _jpk(pola=_pola_rekeczne(), sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW], zakup=[_ZAKUP],
                  podatek_nalezny="2300.00", podatek_naliczony="230.00")
    inny_ns = zwykly.replace(_NS.encode(), b"http://crd.gov.pl/wzor/2026/12/19/14090/")
    wynik = podglad.przejrz_jpk(inny_ns)
    assert wynik.zgodne is True, wynik.rozbieznosci
    kwartalny = zwykly.replace(
        b"<Miesiac>10</Miesiac>",
        b"<Kwartal>4</Kwartal>",
    ).replace(
        b"<WariantFormularzaDekl>23</WariantFormularzaDekl>",
        b"<WariantFormularzaDekl>23</WariantFormularzaDekl><DataOd>2026-10-01</DataOd><DataDo>2026-12-31</DataDo>",
    )
    naglowek = dict(podglad.przejrz_jpk(kwartalny).naglowek)
    assert naglowek["Kwartał"] == "4"
    assert "Miesiąc" not in naglowek
    assert naglowek["Od"] == "2026-10-01"
    assert naglowek["Do"] == "2026-12-31"


def test_fp_liczony_w_wierszach_nie_w_deklaracji():
    fp = _wiersz_sprzedaz(3, {"K_10": "300.00", "K_19": "700.00", "K_20": "161.00"}, fp=True)
    bajty = _jpk(
        pola=_pola_rekeczne(),
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW, fp],
        zakup=[_ZAKUP],
        liczba_spr=3,
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    wynik = podglad.przejrz_jpk(bajty)
    assert wynik.zgodne is True
    assert wynik.liczba_wierszy_sprzedazy == 3
    assert wynik.liczba_fp == 1
    assert wynik.suma_netto_sprzedazy == Decimal("15000.00")
    assert "K_19" in {k.kod for k in wynik.sumy_k}
    assert all(k.kwota != Decimal("700.00") for k in wynik.sumy_k)


def test_nazwy_pol_sa_z_objasnien_mf():
    assert podglad.NAZWY_POL["P_10"].startswith("Wysokość podstawy opodatkowania")
    assert "P_70" not in podglad.NAZWY_POL
    assert "P_69" in podglad.NAZWY_POL
    assert "P_360" in podglad.NAZWY_POL
    # Kolejność schemy: P_36, P_360, P_37.
    wynik = podglad.przejrz_jpk(_jpk(sprzedaz=[_SPRZEDAZ_23]))
    kody = [p.kod for p in wynik.deklaracja]
    assert kody.index("P_360") == kody.index("P_36") + 1
    assert kody.index("P_37") == kody.index("P_360") + 1


@pytest.mark.parametrize(
    ("opis", "zmiana", "oczekiwane"),
    [
        ("P_20", {"pola": {"P_20": "2301"}}, ("P_20", "P_38")),
        ("P_10", {"pola": {"P_10": "4999"}}, ("P_10", "P_37")),
        ("P_37", {"pola": {"P_37": "14999"}}, ("P_37",)),
        ("P_38", {"pola": {"P_38": "2301"}}, ("P_38",)),
        ("P_43", {"pola": {"P_43": "229"}}, ("P_43", "P_48")),
        ("P_48", {"pola": {"P_48": "229"}}, ("P_48",)),
        ("PodatekNalezny", {"podatek_nalezny": "2299.99"}, ("PodatekNalezny",)),
        ("PodatekNaliczony", {"podatek_naliczony": "230.01"}, ("PodatekNaliczony",)),
        ("LiczbaWierszySprzedazy", {"liczba_spr": 3}, ("LiczbaWierszySprzedazy",)),
        ("LiczbaWierszyZakupow", {"liczba_zak": 0}, ("LiczbaWierszyZakupow",)),
    ],
)
def test_jedna_zla_suma_to_nazwane_rozbieznosci(opis, zmiana, oczekiwane):
    """Jedna zła liczba czerwieni TYLKO pola, które z niej wynikają: pole
    składane (P_37, P_38, P_48) liczy się z pól P_ z pliku, więc zła P_20
    psuje też P_38. Nic poza tym nie czerwienieje."""
    pola = _pola_rekeczne()
    pola.update(zmiana.get("pola", {}))
    bajty = _jpk(
        pola=pola,
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        liczba_spr=zmiana.get("liczba_spr"),
        liczba_zak=zmiana.get("liczba_zak"),
        podatek_nalezny=zmiana.get("podatek_nalezny", "2300.00"),
        podatek_naliczony=zmiana.get("podatek_naliczony", "230.00"),
    )
    wynik = podglad.przejrz_jpk(bajty)
    assert _kody_rozbieznosci(wynik) == oczekiwane
    assert wynik.zgodne is False
    zdanie = wynik.rozbieznosci[0]
    if opis in {"P_20", "P_10"}:
        assert "bez faktur FP" in zdanie
        assert "w pliku" in zdanie and "daje" in zdanie
    if opis in {"P_37", "P_38", "P_48"}:
        assert "suma pól" in zdanie


def test_fp_w_deklaracji_jest_rozbieznoscia():
    # Faktura FP wpisana do P_10 (5300 = 5000 + 300) i do P_37: broszura MF
    # mówi, że w deklaracji się jej nie uwzględnia, więc suma K_10 bez FP
    # (5000) nie zgadza się z P_10. P_37 zgadza się, bo jest sumą pól P_
    # z pliku (5300 + 10000), a nie ewidencji: kontrola wskazuje JEDNO
    # pole, które psuje resztę.
    fp = _wiersz_sprzedaz(3, {"K_10": "300.00"}, fp=True)
    bajty = _jpk(
        pola={**_pola_rekeczne(), "P_10": "5300", "P_37": "15300"},
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW, fp],
        zakup=[_ZAKUP],
        liczba_spr=3,
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    wynik = podglad.przejrz_jpk(bajty)
    assert _kody_rozbieznosci(wynik) == ("P_10",)
    assert "suma K_10 bez faktur FP daje 5000 zł" in wynik.rozbieznosci[0]


def test_brakujace_pole_opcjonalne_liczy_sie_jak_zero():
    # P_10 jest opcjonalne: brak elementu przy wierszach K_10 na 5000 zł to
    # rozbieżność (pole powinno mieć 5000), brak elementu bez wierszy K_10
    # jest zgodny.
    zle = podglad.przejrz_jpk(
        _jpk(
            pola={"P_10": None, "P_19": "10000", "P_20": "2300", "P_37": "15000", "P_38": "2300", "P_51": "2300"},
            sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
            podatek_nalezny="2300.00",
        )
    )
    assert len(zle.rozbieznosci) == 2
    assert zle.rozbieznosci[0] == "P_10: w pliku 0 zł, suma K_10 bez faktur FP daje 5000 zł."
    assert zle.rozbieznosci[1].startswith("P_37: w pliku 15000 zł, suma pól ")
    assert zle.rozbieznosci[1].endswith(" daje 10000 zł.")
    dobre = podglad.przejrz_jpk(
        _jpk(pola={"P_10": None, "P_19": "10000", "P_20": "2300", "P_37": "10000", "P_38": "2300", "P_51": "2300"},
             sprzedaz=[_SPRZEDAZ_23], podatek_nalezny="2300.00")
    )
    assert dobre.zgodne is True, dobre.rozbieznosci
    assert next(p for p in dobre.deklaracja if p.kod == "P_10").wartosc == ""


def test_p39_nadwyka_z_poprzedniej_wchodzi_do_p48_bez_kontroli():
    # P_39 to kwota z P_62 poprzedniej deklaracji: z samego pliku nie da się
    # jej wyliczyć, ale wchodzi do P_48 (broszura, tabela 17). Suma kontrolna
    # PodatekNaliczony jej nie zawiera (tabela 12).
    pola = {**_pola_rekeczne(), "P_39": "100", "P_48": "330", "P_51": "1970"}
    zgodny = podglad.przejrz_jpk(
        _jpk(pola=pola, sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW], zakup=[_ZAKUP],
             podatek_nalezny="2300.00", podatek_naliczony="230.00")
    )
    assert zgodny.zgodne is True, zgodny.rozbieznosci
    assert {p.kod: p for p in zgodny.deklaracja}["P_39"].zgodne is None
    assert {p.kod: p for p in zgodny.deklaracja}["P_48"].wyliczono == "330"
    zle = podglad.przejrz_jpk(
        _jpk(pola={**_pola_rekeczne(), "P_39": "100"}, sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW], zakup=[_ZAKUP],
             podatek_nalezny="2300.00", podatek_naliczony="230.00")
    )
    assert _kody_rozbieznosci(zle) == ("P_48",)


def test_podatek_wplacany_w_oddzielnym_terminie_nie_wchodzi_do_p38():
    # WNT środka transportu: K_23 = 1000, K_24 = 230, z czego K_35 = 230
    # płatne w terminie z art. 103 ust. 3 (poza P_38 i poza PodatekNalezny
    # tej deklaracji, broszura tabele 9 i 16):
    #   P_37 = 5000 + 10000 + 1000 = 16000, P_38 = 2300 + 230 - 230 = 2300,
    #   PodatekNalezny = 2300 + 230 - 230 = 2300.00, P_51 = 2300 - 230 = 2070.
    wnt = _wiersz_sprzedaz(3, {"K_23": "1000.00", "K_24": "230.00", "K_35": "230.00"})
    pola = {**_pola_rekeczne(), "P_23": "1000", "P_24": "230", "P_35": "230", "P_37": "16000"}
    zgodny = podglad.przejrz_jpk(
        _jpk(pola=pola, sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW, wnt], zakup=[_ZAKUP],
             podatek_nalezny="2300.00", podatek_naliczony="230.00")
    )
    assert zgodny.zgodne is True, zgodny.rozbieznosci
    assert {p.kod: p for p in zgodny.deklaracja}["P_38"].wyliczono == "2300"
    bez_odjecia = podglad.przejrz_jpk(
        _jpk(pola={**pola, "P_38": "2530"}, sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW, wnt], zakup=[_ZAKUP],
             podatek_nalezny="2300.00", podatek_naliczony="230.00")
    )
    assert _kody_rozbieznosci(bez_odjecia) == ("P_38",)
    suma_ctrl = podglad.przejrz_jpk(
        _jpk(pola=pola, sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW, wnt], zakup=[_ZAKUP],
             podatek_nalezny="2530.00", podatek_naliczony="230.00")
    )
    assert _kody_rozbieznosci(suma_ctrl) == ("PodatekNalezny",)


def test_zaokraglenie_do_zlotego_w_polowie_w_gore():
    # Dwa wiersze po 0,25 VAT = 0,50 razem: P_20 = 1 (art. 63 Ordynacji).
    w1 = _wiersz_sprzedaz(1, {"K_19": "1.00", "K_20": "0.25"})
    w2 = _wiersz_sprzedaz(2, {"K_19": "1.00", "K_20": "0.25"})
    pola = {"P_10": "0", "P_19": "2", "P_20": "1", "P_37": "2", "P_38": "1", "P_51": "1"}
    zgodny = podglad.przejrz_jpk(_jpk(pola=pola, sprzedaz=[w1, w2]))
    assert zgodny.zgodne is True, zgodny.rozbieznosci
    zly = podglad.przejrz_jpk(_jpk(pola={**pola, "P_20": "0"}, sprzedaz=[w1, w2]))
    assert zly.rozbieznosci[0] == "P_20: w pliku 0 zł, suma K_20 bez faktur FP daje 1 zł."
    assert _kody_rozbieznosci(zly) == ("P_20", "P_38")


def test_ujemna_suma_korekty_przechodzi():
    w = _wiersz_sprzedaz(1, {"K_19": "-100.00", "K_20": "-23.00"})
    wynik = podglad.przejrz_jpk(
        _jpk(pola={"P_19": "-100", "P_20": "-23", "P_37": "-100", "P_38": "-23"}, sprzedaz=[w])
    )
    assert wynik.zgodne is True, wynik.rozbieznosci
    assert wynik.suma_netto_sprzedazy == Decimal("-100.00")


def test_sumy_kontrolne_i_pola_obejmuja_kazda_kolumne_z_krotek():
    # Ręcznie, bez FP. Sprzedaż: K_16+K_18+K_24+K_26+K_28+K_30+K_32+K_33+K_34 = 4500, minus
    # K_35+K_36+K_360 = 60, czyli PodatekNalezny 4440. Zakup: K_41+K_43+K_44+K_45+K_46+K_47
    # = 150+230+40+50+60+70 = 600, czyli PodatekNaliczony 600. P_38 = 4440 (te same kolumny,
    # P_35+P_36+P_360 odjęte), P_48 = 600, P_51 = 4440 - 600 = 3840.
    sprzedaz = _wiersz_sprzedaz(1, {
        "K_16": "100.00", "K_18": "200.00", "K_24": "300.00", "K_26": "400.00",
        "K_28": "500.00", "K_30": "600.00", "K_32": "700.00", "K_33": "800.00",
        "K_34": "900.00", "K_35": "10.00", "K_36": "20.00", "K_360": "30.00",
    })
    zakup = _wiersz_zakup(1, {
        "K_41": "150.00", "K_43": "230.00", "K_44": "40.00",
        "K_45": "50.00", "K_46": "60.00", "K_47": "70.00",
    })
    pola = {
        "P_16": "100", "P_18": "200", "P_24": "300", "P_26": "400", "P_28": "500",
        "P_30": "600", "P_32": "700", "P_33": "800", "P_34": "900",
        "P_35": "10", "P_36": "20", "P_360": "30", "P_38": "4440",
        "P_41": "150", "P_43": "230", "P_44": "40", "P_45": "50", "P_46": "60",
        "P_47": "70", "P_48": "600", "P_51": "3840",
    }
    bajty = _jpk(pola=pola, sprzedaz=[sprzedaz], zakup=[zakup],
                 podatek_nalezny="4440.00", podatek_naliczony="600.00")
    wynik = podglad.przejrz_jpk(bajty)
    assert wynik.rozbieznosci == ()
    kwoty = {p.kod: p.wartosc for p in wynik.deklaracja}
    assert kwoty["P_38"] == "4440"
    assert kwoty["P_48"] == "600"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


def _zasiej_rejestry(conn: sqlite3.Connection) -> None:
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    f_zwolniona = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("zw", "5000.00", "0.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    rv.zasilanie_sprzedaz(conn, f_zwolniona)
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")


def test_plik_wygenerowany_przez_program_jest_zgodny(conn, cfg):
    _zasiej_rejestry(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    podglad_wynik = podglad.przejrz_jpk(wynik.xml_bytes, nazwa_pliku="JPK_V7M_2026-10.xml")
    assert podglad_wynik.zgodne is True, podglad_wynik.rozbieznosci
    assert podglad_wynik.suma_netto_sprzedazy == Decimal("15000.00")
    assert podglad_wynik.liczba_wierszy_sprzedazy == 2
    pola = {p.kod: p for p in podglad_wynik.deklaracja}
    assert pola["P_51"].wartosc == "2070"
    assert dict(podglad_wynik.podmiot)["NIP"] == "1122003017"
    assert dict(podglad_wynik.naglowek)["Kod urzędu skarbowego"] == _KOD_URZEDU_TESTOWY
    tekst = podglad_wynik.tekst()
    assert "Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją." in tekst
    assert "P_19 Wysokość podstawy opodatkowania" in tekst
    assert "P_51 Wysokość podatku podlegająca wpłacie do urzędu skarbowego: 2070" in tekst


def test_usluga_czyta_wygenerowany_plik_i_odmawia_bez_niego(conn, cfg):
    with pytest.raises(VatJpkError) as odmowa:
        uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn, _OKRES)
    assert _OKRES in str(odmowa.value)
    assert uslugi_jpk.podglad_upo_wysylki(conn, _OKRES) is None


def test_usluga_czyta_plik_z_dysku_i_bajty(tmp_path: Path):
    plik = tmp_path / "JPK_V7M_2026-10.xml"
    plik.write_bytes(_jpk(pola=_pola_rekeczne(), sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW], zakup=[_ZAKUP],
                          podatek_nalezny="2300.00", podatek_naliczony="230.00"))
    z_dysku = uslugi_jpk.podglad_v7m_z_pliku(plik)
    z_bajtow = uslugi_jpk.podglad_v7m_z_bajtow(plik.name, plik.read_bytes())
    assert z_dysku == z_bajtow
    assert z_dysku.zgodne is True


@pytest.mark.parametrize(
    ("bajty", "fragment"),
    [
        (b"to nie jest xml", "nie jest poprawnym XML"),
        (b"<Faktura><Kod>1</Kod></Faktura>", "element główny to 'Faktura'"),
        (
            f'<JPK xmlns="{_NS}"><Ewidencja/></JPK>'.encode(),
            "brakuje elementu „Deklaracja”",
        ),
        (
            f'<JPK xmlns="{_NS}"><Deklaracja><Pouczenia>1</Pouczenia></Deklaracja><Ewidencja/></JPK>'.encode(),
            "brakuje elementu „Naglowek”",
        ),
    ],
)
def test_plik_nie_jpk_to_odmowa_z_nazwa(bajty, fragment):
    with pytest.raises(VatJpkError) as odmowa:
        podglad.przejrz_jpk(bajty, nazwa_pliku="cudzy.xml")
    assert odmowa.value.kod == "jpk.podglad_nie_jpk"
    assert "cudzy.xml" in str(odmowa.value)
    assert fragment in str(odmowa.value)


def test_kwota_niebedaca_liczba_to_odmowa():
    bajty = _jpk(pola={**_pola_rekeczne(), "P_19": "dziesiec tysiecy"}, sprzedaz=[_SPRZEDAZ_23])
    with pytest.raises(VatJpkError, match="P_19") as odmowa:
        podglad.przejrz_jpk(bajty)
    assert odmowa.value.kod == "jpk.podglad_nie_jpk"


def test_encja_zewnetrzna_nie_jest_czytana(tmp_path: Path):
    # Kompletny, poprawny JPK, a encja siedzi w polu NazwaSystemu. Sama odmowa brakiem
    # Ewidencji nie dowodzi ochrony: przy rozwijaniu encji plik też byłby odrzucony.
    sekret = tmp_path / "sekret.txt"
    sekret.write_text("haslo", encoding="utf-8")
    bajty = _jpk(pola=_pola_rekeczne(), sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW], zakup=[_ZAKUP],
                 podatek_nalezny="2300.00", podatek_naliczony="230.00")
    bajty = bajty.replace(
        b"<NazwaSystemu>Eliczydlo</NazwaSystemu>", b"<NazwaSystemu>&x;</NazwaSystemu>"
    ).replace(
        b"<JPK ",
        f'<!DOCTYPE JPK [<!ENTITY x SYSTEM "{sekret.as_posix()}">]>\n<JPK '.encode(),
        1,
    )
    wynik = podglad.przejrz_jpk(bajty)
    assert "haslo" not in wynik.tekst()
    assert "Nazwa systemu" not in wynik.tekst()


_UPO = """<?xml version="1.0" encoding="UTF-8"?>
<upo:Potwierdzenie xmlns:upo="http://upo.schematy.mf.gov.pl/2026/01/01/jez/">
  <upo:NazwaPodmiotuPrzyjmujacego>Dowolny Urząd Skarbowy</upo:NazwaPodmiotuPrzyjmujacego>
  <upo:NumerReferencyjny>ABCD1234567890EFGH234567890IJKL</upo:NumerReferencyjny>
  <upo:DataWplyniecia>2026-11-20T08:15:00+01:00</upo:DataWplyniecia>
  <upo:SkrotDokumentu>0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef</upo:SkrotDokumentu>
  <upo:SkrotZlozonejStruktury>fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210</upo:SkrotZlozonejStruktury>
  <upo:NazwaStrukturyLogicznej>JPK_V7M(3)</upo:NazwaStrukturyLogicznej>
  <upo:NIP1>1122003017</upo:NIP1>
  <upo:KodUrzedu>0202</upo:KodUrzedu>
  <upo:StempelCzasu>2026-11-20T08:15:05+01:00</upo:StempelCzasu>
</upo:Potwierdzenie>
""".encode()


def test_upo_czytelne_pola():
    wynik = podglad.przejrz_upo(_UPO, nazwa_pliku="upo.xml")
    assert wynik.numer_referencyjny == "ABCD1234567890EFGH234567890IJKL"
    assert wynik.data_wplyniecia == "2026-11-20T08:15:00+01:00"
    assert wynik.skrot_dokumentu.startswith("0123456789abcdef")
    assert dict(wynik.pola)["NIP1"] == "1122003017"
    assert dict(wynik.pola)["Struktura logiczna"] == "JPK_V7M(3)"
    assert wynik.tekst().startswith("Podmiot przyjmujący: Dowolny Urząd Skarbowy")


@pytest.mark.parametrize(
    ("nazwa", "fragment"),
    [
        ("<Potwierdzenie><DataWplyniecia>2026-11-20</DataWplyniecia></Potwierdzenie>", "Numer referencyjny"),
        ("<Potwierdzenie><NumerReferencyjny>X</NumerReferencyjny></Potwierdzenie>", "Data i czas wpływu"),
        ("<Dokument/>", "element główny to 'Dokument'"),
    ],
)
def test_upo_bez_dowodu_zlozenia_to_odmowa(nazwa, fragment):
    with pytest.raises(VatJpkError) as odmowa:
        podglad.przejrz_upo(nazwa.encode(), nazwa_pliku="upo.html")
    assert odmowa.value.kod == "jpk.podglad_nie_upo"
    assert "upo.html" in str(odmowa.value)
    assert fragment in str(odmowa.value)


def test_usluga_czyta_upo_z_dysku_i_z_wiersza_wysylki(conn, cfg, tmp_path: Path):
    # Wysyłka ma klucz obcy do deklaracji, więc najpierw plik wygenerowany.
    _zasiej_rejestry(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    plik = tmp_path / "upo.xml"
    plik.write_bytes(_UPO)
    assert uslugi_jpk.podglad_upo_z_pliku(plik) == uslugi_jpk.podglad_upo_z_bajtow(plik.name, _UPO)
    assert uslugi_jpk.podglad_upo_wysylki(conn, _OKRES) is None
    # Wysyłka na bramkę testową nie jest złożeniem: bez jawnego środowiska UPO testowe
    # nie wychodzi, a na żądanie niesie napis, że nie ma mocy złożenia.
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
        "upo_ref, sciezka_upo, komunikat_bledu) VALUES (?, 'token_eus', 'test', 'przetworzone', "
        "'ABCD1234567890EFGH234567890IJKL', 'UPO-1', ?, NULL)",
        (_OKRES, str(plik)),
    )
    conn.commit()
    assert uslugi_jpk.podglad_upo_wysylki(conn, _OKRES) is None
    wynik = uslugi_jpk.podglad_upo_wysylki(conn, _OKRES, "test")
    assert wynik is not None
    assert wynik.numer_referencyjny == "ABCD1234567890EFGH234567890IJKL"
    assert wynik.uwaga == uslugi_jpk.UWAGA_SRODOWISKO_TEST
    assert wynik.tekst().startswith("Środowisko TEST, bez mocy złożenia")
    # Złożenie produkcyjne ma SWÓJ plik (bez znacznika), nie ten sam: wspólny plik
    # byłby odmową zapisu (`_straz_pliku_upo`), a nie stanem, który podgląd ma przyjmować.
    prod_plik = tmp_path / "JPK_V7M_2026-10-UPO.xml"
    prod_plik.write_bytes(_UPO)
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
        "upo_ref, sciezka_upo, komunikat_bledu) VALUES (?, 'token_eus', 'prod', 'przetworzone', "
        "'ABCD1234567890EFGH234567890IJKL', 'UPO-2', ?, NULL)",
        (_OKRES, str(prod_plik)),
    )
    conn.commit()
    prod = uslugi_jpk.podglad_upo_wysylki(conn, _OKRES)
    assert prod is not None
    assert prod.uwaga is None


def _zaleglo_zapis(conn: sqlite3.Connection, sciezka: Path) -> None:
    """Nowsza treść pliku czeka w `plik_oczekujacy`, bo zapis po commicie nie trafił na dysk. Na dysku zostaje stara."""
    wpis_id = conn.execute("SELECT MAX(id) FROM dziennik_zdarzen").fetchone()[0]
    conn.execute(
        "INSERT INTO plik_oczekujacy (wpis_id, sciezka, bajty) VALUES (?, ?, ?)",
        (wpis_id, str(sciezka), sqlite3.Binary(b"<JPK>nowsza</JPK>")),
    )
    conn.commit()


def test_podglad_i_pobranie_v7m_odmawiaja_gdy_nowsza_wersja_czeka_na_zapis(conn, cfg):
    """Na dysku jest plik z pierwszej generacji, a nowsza treść czeka w `plik_oczekujacy`. Podgląd i ścieżka do
    pobrania mają odmówić kodem `jpk.plik_zalegly_zapis`, a nie pokazać stary plik. Przed poprawką obie funkcje
    czytały plik z dysku i nie zgłaszały odmowy. Ścieżka przed zapisem zaległym jest ta sama, co przy generacji."""
    _zasiej_rejestry(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, _OKRES, Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert uslugi_jpk.sciezka_zapisanego_pliku(conn, _OKRES, "JPK_V7M") == wynik.sciezka_xml
    _zaleglo_zapis(conn, wynik.sciezka_xml)

    with pytest.raises(VatJpkError) as odmowa_podgladu:
        uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn, _OKRES)
    assert odmowa_podgladu.value.kod == "jpk.plik_zalegly_zapis"
    assert "plik ponow" in str(odmowa_podgladu.value)
    assert "Nic nie wysłano" not in str(odmowa_podgladu.value)

    with pytest.raises(VatJpkError) as odmowa_pobrania:
        uslugi_jpk.sciezka_zapisanego_pliku(conn, _OKRES, "JPK_V7M")
    assert odmowa_pobrania.value.kod == "jpk.plik_zalegly_zapis"


def test_podglad_upo_z_brakujacym_plikiem_odmawia_z_nazwa_i_rada(conn, cfg, tmp_path: Path):
    """Wysyłka wskazuje UPO, którego nie ma na dysku (katalog przeniesiony albo plik usunięty). Podgląd ma odmówić
    kodem `jpk.brak_pliku_upo` z nazwą pliku, okresem i radą. Przed poprawką wychodził z niego surowy
    FileNotFoundError z systemu plików."""
    _zasiej_rejestry(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, _OKRES, Decimal("0"))
    v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    brak = tmp_path / "przeniesiony" / "JPK_V7M_2026-10-UPO.xml"
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
        "upo_ref, sciezka_upo, komunikat_bledu) VALUES (?, 'token_eus', 'prod', 'przetworzone', "
        "'ABCD1234567890EFGH234567890IJKL', 'UPO-3', ?, NULL)",
        (_OKRES, str(brak)),
    )
    conn.commit()

    with pytest.raises(VatJpkError) as odmowa:
        uslugi_jpk.podglad_upo_wysylki(conn, _OKRES)
    assert odmowa.value.kod == "jpk.brak_pliku_upo"
    assert "JPK_V7M_2026-10-UPO.xml" in str(odmowa.value)
    assert _OKRES in str(odmowa.value)
    assert "plik ponow" in str(odmowa.value)


def test_pole_bez_wzoru_jest_wymienione_zamiast_zgody_z_ewidencja():
    """Plik z P_51 = 0, a podatek 2300 - 230 = 2070 zł (liczone ręcznie). P_51 nie ma wzoru w programie, więc
    kontrola go nie obejmuje: komunikat ma go wymienić, a nie zakończyć samym „zgadzają się”.
    Przed poprawką pola nie było na liście, bo lista nie istniała."""
    bajty = _jpk(
        pola={**_pola_rekeczne(), "P_51": "0"},
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    wynik = podglad.przejrz_jpk(bajty)

    assert wynik.zgodne is True
    kody = [linia.split(" ", 1)[0] for linia in wynik.nie_objete]
    assert "P_51" in kody
    assert any(linia.startswith("P_51 ") and linia.endswith(": 0 zł") for linia in wynik.nie_objete)
    assert not {"P_19", "P_37", "P_38", "P_48"} & set(kody)
    assert "Pola w pliku, których kontrola nie objęła" in wynik.tekst()
    assert "Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją." in wynik.tekst()
