"""Usługa rozrachunków na prawdziwej bazie: przykłady 14.1 do 14.13 z opisu kroku N08-1-14.

Wartości z opisu są w komentarzu nad każdym testem. Dekrety zapisuje usługa dekretu, więc reguły dekretu
też biorą w tym udział. Dane są fikcyjne.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    WprowadzBilansOtwarcia,
    ZapiszDekret,
)
from eliczydlo.moduly.ksiegi.dane_konto import DodajKonto, WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_rozrachunki import (
    CofnijRozliczenie,
    KandydatRozliczenia,
    OtworzRozrachunek,
    PokazKandydatow,
    PokazRozrachunki,
    RozliczRozrachunek,
    ZmienTermin,
)
from eliczydlo.moduly.ksiegi.operacje_rozrachunki import OPERACJE as OPERACJE_ROZRACHUNKOW
from eliczydlo.operacje.deklaracja import Skutek, WynikLista
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _poz(konto: str, strona: Strona, kwota: str) -> PozycjaDekretu:
    return PozycjaDekretu(konto=konto, strona=strona, kwota=Decimal(kwota), waluta=None, kwota_waluty=None)


def _dekret(
    k: Kontekst,
    dzien: str,
    pozycje: tuple[PozycjaDekretu, ...],
    numer: str,
    rodzaj: RodzajDowodu = RodzajDowodu.ZEWNETRZNY_WLASNY,
    opis: str = "Operacja",
) -> int:
    ujecie = date.fromisoformat(dzien)
    wynik = usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=ujecie,
            data_ujecia=ujecie,
            rodzaj_dowodu=rodzaj,
            numer_dowodu=numer,
            data_dowodu=None,
            opis=opis,
            osoba_odpowiedzialna="Anna",
            pozycje=pozycje,
        ),
    )
    return wynik.id


def _zapis(k: Kontekst, dekret_id: int, konto: str) -> int:
    wiersz = k.conn.execute(
        "SELECT z.id FROM zapis AS z JOIN konto AS kk ON kk.id = z.konto_id WHERE z.dekret_id = ? AND kk.numer = ?",
        (dekret_id, konto),
    ).fetchone()
    return int(wiersz[0])


def _otworz(k: Kontekst, zapis_id: int, termin: date | None = None) -> int:
    return usluga.otworz_rozrachunek(k, OtworzRozrachunek(zapis_id=zapis_id, kontrahent_id=None, termin=termin))


def _faktura(k: Kontekst, termin: date | None = date(2027, 1, 19)) -> tuple[int, int]:
    # Faktura sprzedaży 5.01.2027: Wn 200.A 1230, przychód 1000, VAT 230, termin 19.01.2027.
    dekret = _dekret(
        k,
        "2027-01-05",
        (_poz("200.A", Strona.WN, "1230.00"), _poz("700", Strona.MA, "1000.00"), _poz("221", Strona.MA, "230.00")),
        "FV 7",
        opis="Sprzedaż",
    )
    return dekret, _otworz(k, _zapis(k, dekret, "200.A"), termin)


def _wplata(k: Kontekst, dzien: str, kwota: str, numer: str) -> tuple[int, int]:
    # Wpłata na 200.A: Ma na koncie kontrahenta, Wn na banku.
    dekret = _dekret(
        k,
        dzien,
        (_poz("130", Strona.WN, kwota), _poz("200.A", Strona.MA, kwota)),
        numer,
        rodzaj=RodzajDowodu.ZEWNETRZNY_OBCY,
        opis="Wpłata",
    )
    return dekret, _zapis(k, dekret, "200.A")


def _rozlicz(k: Kontekst, rozrachunek: int, zapis: int, dzien: str, kwota: str) -> int:
    return usluga.rozlicz_rozrachunek(
        k,
        RozliczRozrachunek(rozrachunek_id=rozrachunek, zapis_id=zapis, dzien=date.fromisoformat(dzien), kwota=Decimal(kwota)),
    )


def _otwarte(k: Kontekst, dzien: date) -> list[Decimal]:
    return [otwarty.kwota for otwarty in usluga.otwarte_rozrachunki(k, dzien)]


def _suma(wartosci: list[Decimal]) -> Decimal:
    return sum(wartosci, Decimal("0"))


def _odmowa(funkcja: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value.kod


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Callable[[], Kontekst]]:
    conn = baza_testowa(tmp_path / "firma.sqlite")

    def otworz() -> Kontekst:
        f = Firma(
            id="firma-zoo",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_ZOO),),
        )
        k = dataclasses.replace(kontekst_testowy(conn), firma=f, przepisy=PRZEPISY, zegar=Zegar(_ZEGAR))
        usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
        usluga.otworz_okres(
            k, OtworzOkres("2027", date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY, None, None)
        )
        for numer in ("200.A", "200.B", "200.C"):
            usluga.dodaj_konto(k, DodajKonto(numer=numer, nazwa=f"Kontrahent {numer}", rodzaj=None, typ_salda=None, w_dniu=None))
        return k

    yield otworz
    conn.close()


# --- Krok 14: rozrachunki ---


def test_14_1_otwarte_na_31_01(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.1: otwarte na 31.01 to 1230,00, strona WN.
    k = firma()
    _faktura(k)
    otwarte = usluga.otwarte_rozrachunki(k, date(2027, 1, 31))
    assert [(o.kwota, o.strona) for o in otwarte] == [(Decimal("1230.00"), Strona.WN)]


def test_14_2_wplata_zmniejsza_reszte(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.2: wpłata 1000,00 z 1.02; otwarte na 31.01 to 1230,00, na 1.02 to 230,00.
    k = firma()
    _, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "1000.00")
    assert _otwarte(k, date(2027, 1, 31)) == [Decimal("1230.00")]
    assert _otwarte(k, date(2027, 2, 1)) == [Decimal("230.00")]


@pytest.mark.parametrize(
    ("kwota", "zostaje", "kod"),
    [("229.99", "0.01", None), ("230.00", "0.00", None), ("230.01", None, "ksiegi.rozliczenie_ponad_reszte")],
)
def test_14_3_rozliczenie_wzgledem_reszty(
    firma: Callable[[], Kontekst], kwota: str, zostaje: str | None, kod: str | None
) -> None:
    # Przykład 14.3, każdy wiersz osobno po 14.2: 229,99 przechodzi i zostaje 0,01; 230,00 zostaje 0; 230,01 odmawia.
    k = firma()
    _, rozrachunek = _faktura(k)
    _, pierwsza = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, pierwsza, "2027-02-01", "1000.00")
    _, druga = _wplata(k, "2027-02-01", "1000.00", "WPL 2")
    if kod is not None:
        assert _odmowa(lambda: _rozlicz(k, rozrachunek, druga, "2027-02-01", kwota)) == kod
        return
    _rozlicz(k, rozrachunek, druga, "2027-02-01", kwota)
    assert _suma(_otwarte(k, date(2027, 2, 1))) == Decimal(zostaje or "0")


def test_14_4_rozliczenie_innym_kontem_i_przeciwna_strona(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.4: zapis z 200.B i zapis Wn 200.A nie zmniejszają rozrachunku 200.A; oba `ksiegi.rozliczenie_inne_konto`.
    k = firma()
    _, rozrachunek = _faktura(k)
    inne = _dekret(k, "2027-02-01", (_poz("130", Strona.WN, "500.00"), _poz("200.B", Strona.MA, "500.00")), "WPL 3")
    tak_samo = _dekret(k, "2027-02-01", (_poz("200.A", Strona.WN, "50.00"), _poz("130", Strona.MA, "50.00")), "KOR 1")
    assert _odmowa(lambda: _rozlicz(k, rozrachunek, _zapis(k, inne, "200.B"), "2027-02-01", "100.00")) == (
        "ksiegi.rozliczenie_inne_konto"
    )
    assert _odmowa(lambda: _rozlicz(k, rozrachunek, _zapis(k, tak_samo, "200.A"), "2027-02-01", "50.00")) == (
        "ksiegi.rozliczenie_inne_konto"
    )


def test_14_5_storno_wplaty_cofa_rozliczenie_z_dniem_storna(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.5: storno dekretu wpłaty ze stornem z 10.02; na 9.02 zostaje 230,00, na 10.02 1230,00.
    k = firma()
    _, rozrachunek = _faktura(k)
    wplata_dekret, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "1000.00")
    usluga.stornuj_dekret(
        k, StornujDekret(dekret_id=wplata_dekret, data_ujecia=date(2027, 2, 10), powod="Pomyłka wpłaty")
    )
    assert _suma(_otwarte(k, date(2027, 2, 9))) == Decimal("230.00")
    assert _suma(_otwarte(k, date(2027, 2, 10))) == Decimal("1230.00")


def test_14_6_storno_faktury_przy_czynnej_wplacie_odmawia(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.6: storno faktury przy czynnej wpłacie: najpierw zapłata, `ksiegi.rozrachunek_rozliczony`.
    k = firma()
    faktura, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "1000.00")
    kod = _odmowa(
        lambda: usluga.stornuj_dekret(k, StornujDekret(dekret_id=faktura, data_ujecia=date(2027, 2, 15), powod="Błąd"))
    )
    assert kod == "ksiegi.rozrachunek_rozliczony"


def test_14_7_storno_faktury_po_cofnieciu_wplaty(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.7: faktura stornowana 15.02 po cofnięciu wpłaty; na 14.02 1230,00, na 15.02 brak.
    k = firma()
    faktura, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    rozliczenie = _rozlicz(k, rozrachunek, wplata, "2027-02-01", "1000.00")
    usluga.cofnij_rozliczenie(
        k, CofnijRozliczenie(rozliczenie_id=rozliczenie, dzien=date(2027, 2, 2), powod="Wpłata nie dotyczy faktury")
    )
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=faktura, data_ujecia=date(2027, 2, 15), powod="Błąd"))
    assert _suma(_otwarte(k, date(2027, 2, 14))) == Decimal("1230.00")
    assert _otwarte(k, date(2027, 2, 15)) == []


def test_14_8_rozrachunki_z_wplatami(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.8: po 14.2, na 28.02: kwota 1230,00, kwota_ujeta 1000,00, wpłata 1000,00 z 1.02.
    k = firma()
    _, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "1000.00")
    lista = usluga.rozrachunki_z_wplatami(k, date(2027, 2, 28))
    assert len(lista) == 1
    pozycja = lista[0]
    assert pozycja.kwota == Decimal("1230.00")
    assert pozycja.kwota_ujeta == Decimal("1000.00")
    assert pozycja.numer_dokumentu == "FV 7"
    assert [(w.kwota, w.dzien) for w in pozycja.wplaty] == [(Decimal("1000.00"), date(2027, 2, 1))]


def test_14_9_bilans_otwarcia_bez_dokumentu(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.9: BO Wn 200.C 500,00 bez dokumentu: kwota 500,00, data_dokumentu i kwota_ujeta brak.
    k = firma()
    okres = usluga.okresy_obrotowe(k)[0]
    usluga.wprowadz_bilans_otwarcia(
        k,
        WprowadzBilansOtwarcia(
            okres_obrotowy_id=okres.id,
            inwentarz_z_dnia=date(2026, 12, 31),
            osoba_odpowiedzialna="Anna",
            pozycje=(_poz("200.C", Strona.WN, "500.00"), _poz("130", Strona.MA, "500.00")),
        ),
    )
    lista = usluga.rozrachunki_z_wplatami(k, date(2027, 12, 31))
    assert [(p.kwota, p.data_dokumentu, p.kwota_ujeta) for p in lista] == [(Decimal("500.00"), None, None)]


@pytest.mark.parametrize("konto", ["402", "200"])
def test_14_10_rozrachunek_tylko_na_analityce_zespolu_2(firma: Callable[[], Kontekst], konto: str) -> None:
    # Przykład 14.10: rozrachunek na 402 albo na 200 bez analityki: `ksiegi.nie_konto_rozrachunkowe`.
    k = firma()
    dekret = _dekret(k, "2027-01-05", (_poz(konto, Strona.WN, "100.00"), _poz("130", Strona.MA, "100.00")), "FV 8")
    kod = _odmowa(lambda: _otworz(k, _zapis(k, dekret, konto)))
    assert kod == "ksiegi.nie_konto_rozrachunkowe"


def test_14_11_termin_nie_wczesniejszy_niz_operacja(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.11: termin 4.01.2027 przy operacji 5.01 odmawia; termin równy dniu operacji przechodzi.
    k = firma()
    dekret = _dekret(
        k,
        "2027-01-05",
        (_poz("200.A", Strona.WN, "1230.00"), _poz("700", Strona.MA, "1000.00"), _poz("221", Strona.MA, "230.00")),
        "FV 7",
    )
    zapis = _zapis(k, dekret, "200.A")
    assert _odmowa(lambda: _otworz(k, zapis, date(2027, 1, 4))) == "ksiegi.rozrachunek_termin_zly"
    assert _otworz(k, zapis, date(2027, 1, 5)) > 0


def test_14_12_roznice_saldo_i_otwarte(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.12: ręczny Wn 200.A 50,00 bez rozrachunku: saldo 1280,00, otwarte 1230,00.
    k = firma()
    _faktura(k)
    _dekret(k, "2027-01-31", (_poz("200.A", Strona.WN, "50.00"), _poz("130", Strona.MA, "50.00")), "R 1")
    roznice = usluga.roznice_rozrachunkow(k, date(2027, 1, 31))
    assert [(r.konto, r.saldo, r.otwarte) for r in roznice] == [("200.A", Decimal("1280.00"), Decimal("1230.00"))]


def test_14_13_zbycie_zamyka_rozrachunek_z_dniem_zbycia(firma: Callable[[], Kontekst]) -> None:
    # Przykład 14.13: należność „FV 7” zbyta 15.03 i rozliczona z tym dniem; numer „FV 7”, wpłata 15.03.
    k = firma()
    _, rozrachunek = _faktura(k)
    zbycie = _dekret(
        k,
        "2027-03-15",
        (_poz("130", Strona.WN, "1230.00"), _poz("200.A", Strona.MA, "1230.00")),
        "ZBYCIE 1",
        opis="Zbycie wierzytelności",
    )
    _rozlicz(k, rozrachunek, _zapis(k, zbycie, "200.A"), "2027-03-15", "1230.00")
    lista = usluga.rozrachunki_z_wplatami(k, date(2027, 3, 31))
    assert [(p.numer_dokumentu, [(w.dzien, w.kwota) for w in p.wplaty]) for p in lista] == [
        ("FV 7", [(date(2027, 3, 15), Decimal("1230.00"))])
    ]


def test_lista_na_dzien_dni_po_terminie(firma: Callable[[], Kontekst]) -> None:
    # Lista na 20.01.2027 przy terminie 19.01: 1 dzień po terminie; na 19.01 i 18.01 zero.
    k = firma()
    _faktura(k)
    assert usluga.rozrachunki(k, PokazRozrachunki(date(2027, 1, 20))).wiersze[0].dni_po_terminie == 1
    assert usluga.rozrachunki(k, PokazRozrachunki(date(2027, 1, 19))).wiersze[0].dni_po_terminie == 0
    assert usluga.rozrachunki(k, PokazRozrachunki(date(2027, 1, 18))).wiersze[0].dni_po_terminie == 0


def test_drugie_rozliczenie_tej_samej_pary_odmawia(firma: Callable[[], Kontekst]) -> None:
    # Drugie rozliczenie tej samej pary: `ksiegi.rozliczenie_juz_jest`.
    k = firma()
    _, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "100.00")
    assert _odmowa(lambda: _rozlicz(k, rozrachunek, wplata, "2027-02-01", "100.00")) == "ksiegi.rozliczenie_juz_jest"


def test_nieistniejacy_rozrachunek_odmawia(firma: Callable[[], Kontekst]) -> None:
    # Nieistniejący numer rozrachunku: `ksiegi.brak_rozrachunku`.
    k = firma()
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    assert _odmowa(lambda: _rozlicz(k, 999, wplata, "2027-02-01", "100.00")) == "ksiegi.brak_rozrachunku"


def test_zmiana_terminu_odmawia_wczesniej_niz_operacja(firma: Callable[[], Kontekst]) -> None:
    # Zmiana terminu na dzień przed operacją 5.01 odmawia tym samym kodem co przy otwarciu.
    k = firma()
    _, rozrachunek = _faktura(k)
    kod = _odmowa(lambda: usluga.zmien_termin(k, ZmienTermin(rozrachunek_id=rozrachunek, termin=date(2027, 1, 4))))
    assert kod == "ksiegi.rozrachunek_termin_zly"


def test_kandydaci_pokazuja_tylko_przeciwna_strone_z_wolna_kwota(firma: Callable[[], Kontekst]) -> None:
    # Rozrachunek Wn 200.A 1230 z 5.01 (dekret 1). Wpłata Ma 1000 z 1.02 (dekret 2), po rozliczeniu 400 zostaje 600.
    # Wpłata Ma 250 z 2.02 (dekret 3) stornowana 3.02 (dekret 4) i druga należność Wn 500 nie wchodzą na listę.
    k = firma()
    _, rozrachunek = _faktura(k)
    _, wplata = _wplata(k, "2027-02-01", "1000.00", "WPL 1")
    _rozlicz(k, rozrachunek, wplata, "2027-02-01", "400.00")
    wplata_2, _ = _wplata(k, "2027-02-02", "250.00", "WPL 2")
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=wplata_2, data_ujecia=date(2027, 2, 3), powod="Pomyłka"))
    _dekret(k, "2027-02-04", (_poz("200.A", Strona.WN, "500.00"), _poz("130", Strona.MA, "500.00")), "FV 9")
    wynik = usluga.pokaz_kandydatow(k, PokazKandydatow(rozrachunek_id=rozrachunek))
    assert wynik.wiersze == (
        KandydatRozliczenia(
            zapis_id=wplata,
            numer_dekretu=2,
            dzien=date(2027, 2, 1),
            opis="Wpłata",
            wolna_kwota=Decimal("600.00"),
        ),
    )


def test_operacja_kandydatow_jest_odczytem_z_polem_rozrachunku() -> None:
    # Operacja `ksiegi.rozrachunek_kandydaci` to ODCZYT, który przyjmuje numer rozrachunku, a kolumny pokazują zapis i kwotę.
    operacja = next(op for op in OPERACJE_ROZRACHUNKOW if op.klucz == "ksiegi.rozrachunek_kandydaci")
    assert operacja.polecenie is PokazKandydatow
    assert operacja.skutek is Skutek.ODCZYT
    assert [pole.nazwa for pole in operacja.pola] == ["rozrachunek_id"]
    assert isinstance(operacja.wynik, WynikLista)
    assert [kolumna.nazwa for kolumna in operacja.wynik.kolumny] == [
        "zapis_id",
        "numer_dekretu",
        "dzien",
        "opis",
        "wolna_kwota",
    ]


def test_lista_ma_dwie_kolumny_kwot_i_sumy_osobno(firma: Callable[[], Kontekst]) -> None:
    # Należność Wn 200.A 1230 (FV 7) i zobowiązanie Ma 200.C 400. W każdym wierszu tylko jedna kwota, suma każdej kolumny osobno.
    k = firma()
    _faktura(k)
    dekret = _dekret(k, "2027-01-10", (_poz("402", Strona.WN, "400.00"), _poz("200.C", Strona.MA, "400.00")), "ZAK 1")
    _otworz(k, _zapis(k, dekret, "200.C"))
    lista = usluga.rozrachunki(k, PokazRozrachunki(date(2027, 1, 31)))
    assert lista.naleznosci == Decimal("1230.00")
    assert lista.zobowiazania == Decimal("400.00")
    wiersz_naleznosci, wiersz_zobowiazania = lista.wiersze
    assert (wiersz_naleznosci.naleznosc, wiersz_naleznosci.zobowiazanie) == (Decimal("1230.00"), None)
    assert (wiersz_zobowiazania.naleznosc, wiersz_zobowiazania.zobowiazanie) == (None, Decimal("400.00"))
    operacja = next(op for op in OPERACJE_ROZRACHUNKOW if op.klucz == "ksiegi.rozrachunki")
    assert isinstance(operacja.wynik, WynikLista)
    assert operacja.wynik.suma == (("naleznosc", "naleznosci"), ("zobowiazanie", "zobowiazania"))
