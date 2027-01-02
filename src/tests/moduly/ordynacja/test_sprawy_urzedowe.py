"""Wspólna lista spraw urzędowych: źródła, kolejność, odmowa, stany, czynności i przykłady z opisu N11-3-10.

Zegar 20.01.2027. Dane fikcyjne, źródła podmieniane na poziomie usług źródłowych.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import (
    usluga_decyzja,
    usluga_interpretacja,
    usluga_mdr,
    usluga_pelnomocnictwo,
    usluga_pisma,
    usluga_postepowania,
    usluga_sprawy_urzedowe,
)
from eliczydlo.moduly.ordynacja.dane_decyzja import DecyzjaNaLiscie, WynikDecyzji, Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_interpretacja import InterpretacjaNaLiscie
from eliczydlo.moduly.ordynacja.dane_mdr import RodzajMdr, StanMdr
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import Pelnomocnictwo, RodzajPelnomocnictwa
from eliczydlo.moduly.ordynacja.dane_pisma import Nadawca, SposobPisma, StanPisma
from eliczydlo.moduly.ordynacja.dane_postepowania import (
    ListaPostepowan,
    PodatekPostepowania,
    Postepowanie,
    RodzajPostepowania,
)
from eliczydlo.moduly.ordynacja.dane_sprawy_urzedowe import (
    CzynnoscSprawy,
    LiczbaRodzaju,
    PokazSprawyUrzedowe,
    RodzajSprawy,
    SprawaUrzedowa,
    StanSprawy,
    WynikSprawUrzedowych,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.usluga_sprawy_urzedowe import KOD_MODUL_BLAD
from eliczydlo.operacje.deklaracja import Skutek, typy_pol
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
DZIS = date(2027, 1, 20)

BLOKADA_ZAKONCZONA = "Ta sprawa jest już zakończona."
BLOKADA_TRWA = "Ta sprawa jeszcze trwa."
BLOKADA_ODBIOR = "Dzień odbioru jest już zapisany."
BLOKADA_UNIKANIE = "To dotyczy tylko postępowania o unikanie opodatkowania."
BLOKADA_RATA = "Z tej decyzji zapłacono już ratę."
BLOKADA_PRZEKAZANA = "Ta informacja jest już przekazana."
BLOKADA_NIE_PRZEKAZANA = "Ta informacja nie jest jeszcze przekazana."


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "sprawy_urzedowe.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    return replace(kontekst_testowy(conn), zegar=ZEGAR)


def _pismo(
    id_: int,
    *,
    doreczono: date | None = date(2027, 1, 5),
    odpowiedz_do: date | None = None,
    odpowiedziano: date | None = None,
    zalatwiono: date | None = None,
) -> StanPisma:
    return StanPisma(
        id=id_,
        nadawca=Nadawca.KAS,
        organ="Urząd Skarbowy Testowy",
        znak=f"ZN-{id_}",
        doreczono=doreczono,
        zalozone=True,
        doreczenie_najpozniej=None,
        odpowiedz_do=odpowiedz_do,
        odpowiedziano=odpowiedziano,
        w_terminie=None,
        zalatwiono=zalatwiono,
        uwaga="",
        sposob=SposobPisma.E_DORECZENIE,
        data_odebrania=None,
    )


def _postepowanie(
    id_: int,
    *,
    rodzaj: RodzajPostepowania = RodzajPostepowania.KONTROLA,
    zakonczono: date | None = None,
) -> Postepowanie:
    return Postepowanie(
        id=id_,
        rodzaj=rodzaj,
        organ="Urząd Skarbowy Testowy",
        podatek=PodatekPostepowania.VAT,
        okres=Okres.miesiac(2026, 10),
        wszczeto=date(2026, 11, 2),
        zakonczono=zakonczono,
        decyzja=None,
        doreczono_zawiadomienie=None,
    )


def _decyzja(
    id_: int,
    *,
    kwota: Decimal = Decimal("3000"),
    zaplacono: Decimal = Decimal("0"),
    nastepna_rata: date | None = date(2027, 1, 25),
    rodzaj: RodzajUlgi = RodzajUlgi.PODATEK,
) -> DecyzjaNaLiscie:
    return DecyzjaNaLiscie(
        id=id_,
        zobowiazanie=Zobowiazanie67a.VAT,
        okres="2026-10",
        osoba=None,
        rodzaj=rodzaj,
        data_decyzji=date(2026, 12, 1),
        kwota=kwota,
        zaplacono=zaplacono,
        nastepna_rata=nastepna_rata,
        do_uzupelnienia=False,
    )


def _interpretacja(id_: int, *, otwarta: bool = True) -> InterpretacjaNaLiscie:
    return InterpretacjaNaLiscie(
        id=id_,
        znak=f"DKP-{id_}",
        zakres="VAT, usługi transgraniczne",
        wydac_do=date(2027, 3, 1),
        wydano=None,
        otwarta=otwarta,
    )


def _schemat(id_: int, *, przekazano: date | None = None, nsp: str | None = None) -> StanMdr:
    return StanMdr(
        id=id_,
        rodzaj=RodzajMdr.SCHEMAT,
        przekaz_do=date(2027, 1, 31),
        przekazano=przekazano,
        potwierdzono=None,
        nsp=nsp,
        wycofano=None,
        powod_wycofania=None,
        uwaga="",
    )


def _pelnomocnictwo(id_: int, *, skutek_do: date | None) -> Pelnomocnictwo:
    return Pelnomocnictwo(
        id=id_,
        rodzaj=RodzajPelnomocnictwa.OGOLNE,
        pelnomocnik="Jan Testowy",
        zakres="podatek VAT",
        skutek_od=date(2026, 1, 1),
        skutek_do=skutek_do,
    )


def _zapamietaj(wywolania: list[str], nazwa: str, wynik: object) -> Callable[..., object]:
    def zrodlo(*_: object) -> object:
        wywolania.append(nazwa)
        return wynik

    return zrodlo


def _uruchom(
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pisma: tuple[StanPisma, ...] = (),
    postepowania: tuple[Postepowanie, ...] = (),
    decyzje: tuple[DecyzjaNaLiscie, ...] = (),
    interpretacje: tuple[InterpretacjaNaLiscie, ...] = (),
    schematy: tuple[StanMdr, ...] = (),
    pelnomocnictwa: tuple[Pelnomocnictwo, ...] = (),
    decyzje_blad: Exception | None = None,
    interpretacje_blad: Exception | None = None,
) -> WynikSprawUrzedowych:
    def zrodlo_decyzji(k: Kontekst) -> WynikDecyzji:
        if decyzje_blad is not None:
            raise decyzje_blad
        return WynikDecyzji(wiersze=decyzje, uwagi=())

    def zrodlo_interpretacji(k: Kontekst) -> tuple[InterpretacjaNaLiscie, ...]:
        if interpretacje_blad is not None:
            raise interpretacje_blad
        return interpretacje

    monkeypatch.setattr(usluga_pisma, "pisma", lambda k: pisma)
    monkeypatch.setattr(
        usluga_postepowania,
        "lista_postepowan",
        lambda k, p: ListaPostepowan(wiersze=postepowania, uwagi=()),
    )
    monkeypatch.setattr(usluga_decyzja, "decyzje", zrodlo_decyzji)
    monkeypatch.setattr(usluga_interpretacja, "interpretacje", zrodlo_interpretacji)
    monkeypatch.setattr(usluga_mdr, "mdr", lambda k: schematy)
    monkeypatch.setattr(usluga_pelnomocnictwo, "pelnomocnictwa", lambda k, dzien: pelnomocnictwa)
    return usluga_sprawy_urzedowe.sprawy_urzedowe(_kontekst(conn), PokazSprawyUrzedowe())


def _sprawa(wynik: WynikSprawUrzedowych, rodzaj: RodzajSprawy, wpis_id: int) -> SprawaUrzedowa:
    return next(s for s in wynik.wiersze if s.rodzaj is rodzaj and s.wpis_id == wpis_id)


def _czynnosc(sprawa: SprawaUrzedowa, operacja: str) -> CzynnoscSprawy:
    return next(c for c in sprawa.czynnosci if c.operacja == operacja)


def test_kazde_zrodlo_wolane_raz_w_kolejnosci_rodzajow(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wywolania: list[str] = []
    monkeypatch.setattr(usluga_pisma, "pisma", _zapamietaj(wywolania, "pisma", ()))
    monkeypatch.setattr(
        usluga_postepowania,
        "lista_postepowan",
        _zapamietaj(wywolania, "postepowania", ListaPostepowan(wiersze=(), uwagi=())),
    )
    monkeypatch.setattr(
        usluga_decyzja,
        "decyzje",
        _zapamietaj(wywolania, "decyzje", WynikDecyzji(wiersze=(), uwagi=())),
    )
    monkeypatch.setattr(usluga_interpretacja, "interpretacje", _zapamietaj(wywolania, "interpretacje", ()))
    monkeypatch.setattr(usluga_mdr, "mdr", _zapamietaj(wywolania, "schematy", ()))
    monkeypatch.setattr(usluga_pelnomocnictwo, "pelnomocnictwa", _zapamietaj(wywolania, "pelnomocnictwa", ()))

    usluga_sprawy_urzedowe.sprawy_urzedowe(_kontekst(conn), PokazSprawyUrzedowe())

    assert wywolania == ["pisma", "postepowania", "decyzje", "interpretacje", "schematy", "pelnomocnictwa"]


def test_kolejnosc_otwarte_przed_zakonczonymi_termin_rosnaco_bez_terminu_na_koncu(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(
            _pismo(1, odpowiedz_do=date(2027, 1, 19)),
            _pismo(2, odpowiedz_do=date(2027, 1, 25)),
            _pismo(3, odpowiedz_do=None),
            _pismo(4, odpowiedz_do=date(2027, 1, 18), odpowiedziano=date(2027, 1, 18)),
        ),
        postepowania=(_postepowanie(1),),
        decyzje=(_decyzja(2), _decyzja(3, nastepna_rata=None)),
    )

    assert [(s.rodzaj, s.wpis_id) for s in wynik.wiersze] == [
        (RodzajSprawy.PISMO, 1),
        (RodzajSprawy.PISMO, 2),
        (RodzajSprawy.DECYZJA, 2),
        (RodzajSprawy.PISMO, 3),
        (RodzajSprawy.KONTROLA, 1),
        (RodzajSprawy.PISMO, 4),
        (RodzajSprawy.DECYZJA, 3),
    ]
    assert [s.id for s in wynik.wiersze] == [1, 2, 3, 4, 5, 6, 7]


def test_pismo_po_terminie_a_termin_dzis_nie_jest_po_terminie(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, odpowiedz_do=date(2027, 1, 19)), _pismo(2, odpowiedz_do=DZIS)),
    )

    po_terminie = _sprawa(wynik, RodzajSprawy.PISMO, 1)
    dzisiaj = _sprawa(wynik, RodzajSprawy.PISMO, 2)
    assert (po_terminie.stan, po_terminie.otwarta) == (StanSprawy.PO_TERMINIE, True)
    assert (dzisiaj.stan, dzisiaj.otwarta) == (StanSprawy.OTWARTA, True)


def test_pismo_bez_dnia_odbioru_do_uzupelnienia_odbior_dostepny(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, doreczono=None, odpowiedz_do=date(2027, 2, 1)),),
    )

    sprawa = _sprawa(wynik, RodzajSprawy.PISMO, 1)
    assert sprawa.stan is StanSprawy.DO_UZUPELNIENIA
    assert _czynnosc(sprawa, "ordynacja.pismo_odbierz").blokada == ""


def test_pismo_z_dniem_odbioru_blokuje_odbior(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(conn, monkeypatch, pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)),))

    assert _czynnosc(_sprawa(wynik, RodzajSprawy.PISMO, 1), "ordynacja.pismo_odbierz").blokada == BLOKADA_ODBIOR


def test_pismo_bez_terminu_odpowiedzi_ma_opis_i_brak_terminu(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(conn, monkeypatch, pisma=(_pismo(1, odpowiedz_do=None),))

    sprawa = _sprawa(wynik, RodzajSprawy.PISMO, 1)
    assert sprawa.opis == "Pismo bez terminu odpowiedzi"
    assert sprawa.termin is None


def test_pismo_z_odpowiedzia_zakonczone_odpowiedz_zablokowana(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, odpowiedz_do=date(2027, 1, 18), odpowiedziano=date(2027, 1, 18)),),
    )

    sprawa = _sprawa(wynik, RodzajSprawy.PISMO, 1)
    assert (sprawa.stan, sprawa.otwarta) == (StanSprawy.ZAKONCZONA, False)
    assert _czynnosc(sprawa, "ordynacja.pismo_odpowiedz").blokada == BLOKADA_ZAKONCZONA
    assert _czynnosc(sprawa, "ordynacja.pismo_zalatw").blokada == BLOKADA_ZAKONCZONA
    assert _czynnosc(sprawa, "ordynacja.pismo_wycofaj").blokada == ""


def test_dwa_pisma_otwarte_jedno_zakonczone_liczy_liczbe_rodzaju(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(
            _pismo(1, odpowiedz_do=date(2027, 2, 1)),
            _pismo(2, odpowiedz_do=date(2027, 2, 2)),
            _pismo(3, odpowiedz_do=date(2027, 2, 3), zalatwiono=date(2027, 1, 10)),
        ),
    )

    assert LiczbaRodzaju(RodzajSprawy.PISMO, 2, 3) in wynik.liczby
    assert len(wynik.liczby) == 6


def test_bez_spraw_sesc_liczb_z_zerem(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(conn, monkeypatch)

    assert wynik.liczby == tuple(LiczbaRodzaju(rodzaj, 0, 0) for rodzaj in RodzajSprawy)
    assert wynik.wiersze == ()
    assert wynik.niesprawdzone == ()


def test_kontrola_w_toku_zakonczenie_dostepne_wznowienie_zablokowane(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(conn, monkeypatch, postepowania=(_postepowanie(1, zakonczono=None),))

    sprawa = _sprawa(wynik, RodzajSprawy.KONTROLA, 1)
    assert sprawa.stan is StanSprawy.OTWARTA
    assert _czynnosc(sprawa, "ordynacja.postepowanie_zakoncz").blokada == ""
    assert _czynnosc(sprawa, "ordynacja.postepowanie_wznow").blokada == BLOKADA_TRWA


def test_kontrola_zakonczona_wznowienie_dostepne(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        postepowania=(_postepowanie(1, zakonczono=date(2027, 1, 10)),),
    )

    sprawa = _sprawa(wynik, RodzajSprawy.KONTROLA, 1)
    assert (sprawa.stan, sprawa.otwarta) == (StanSprawy.ZAKONCZONA, False)
    assert _czynnosc(sprawa, "ordynacja.postepowanie_zakoncz").blokada == BLOKADA_ZAKONCZONA
    assert _czynnosc(sprawa, "ordynacja.postepowanie_wznow").blokada == ""


def test_kontrola_i_doreczenie_zawiadomienia_zablokowane_z_powodem(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        postepowania=(
            _postepowanie(1, rodzaj=RodzajPostepowania.KONTROLA),
            _postepowanie(2, rodzaj=RodzajPostepowania.UNIKANIE),
        ),
    )

    kontrola = _sprawa(wynik, RodzajSprawy.KONTROLA, 1)
    unikanie = _sprawa(wynik, RodzajSprawy.KONTROLA, 2)
    assert _czynnosc(kontrola, "ordynacja.postepowanie_doreczenie").blokada == BLOKADA_UNIKANIE
    assert _czynnosc(unikanie, "ordynacja.postepowanie_doreczenie").blokada == ""


def test_opis_kontroli_z_rodzajem_podatkiem_i_okresem(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        postepowania=(
            _postepowanie(1, rodzaj=RodzajPostepowania.KONTROLA),
            _postepowanie(2, rodzaj=RodzajPostepowania.UNIKANIE),
        ),
    )

    assert _sprawa(wynik, RodzajSprawy.KONTROLA, 1).opis == "Kontrola podatkowa, VAT, od 1.10.2026 do 31.10.2026"
    assert _sprawa(wynik, RodzajSprawy.KONTROLA, 2).opis.startswith("Postępowanie o unikanie opodatkowania, VAT, ")


def test_odnosnik_do_kontroli_celno_skarbowej_tylko_przy_kontroli_podatkowej(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        postepowania=(
            _postepowanie(1, rodzaj=RodzajPostepowania.KONTROLA),
            _postepowanie(2, rodzaj=RodzajPostepowania.POSTEPOWANIE),
        ),
    )

    kontrola = _sprawa(wynik, RodzajSprawy.KONTROLA, 1)
    postepowanie = _sprawa(wynik, RodzajSprawy.KONTROLA, 2)
    assert "ordynacja.kontrole_kas" in [c.operacja for c in kontrola.czynnosci]
    assert "ordynacja.kontrole_kas" not in [c.operacja for c in postepowanie.czynnosci]


def test_decyzja_raty_opis_termin_i_wycofanie_zablokowane(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        decyzje=(_decyzja(1, kwota=Decimal("3000"), zaplacono=Decimal("1000"), nastepna_rata=date(2027, 1, 25)),),
    )

    sprawa = _sprawa(wynik, RodzajSprawy.DECYZJA, 1)
    assert sprawa.opis == "Raty: zapłacono 1 000,00 z 3 000,00"
    assert sprawa.termin == date(2027, 1, 25)
    assert sprawa.stan is StanSprawy.OTWARTA
    assert sprawa.organ == "Urząd skarbowy"
    assert _czynnosc(sprawa, "ordynacja.decyzja_wycofaj").blokada == BLOKADA_RATA


def test_decyzja_bez_nastepnej_raty_zakonczona(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(conn, monkeypatch, decyzje=(_decyzja(1, nastepna_rata=None),))

    sprawa = _sprawa(wynik, RodzajSprawy.DECYZJA, 1)
    assert (sprawa.stan, sprawa.otwarta, sprawa.termin) == (StanSprawy.ZAKONCZONA, False, None)
    assert _czynnosc(sprawa, "ordynacja.decyzja_wycofaj").blokada == ""


def test_decyzja_skladki_ma_organ_zus(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(conn, monkeypatch, decyzje=(_decyzja(1, rodzaj=RodzajUlgi.SKLADKA),))

    assert _sprawa(wynik, RodzajSprawy.DECYZJA, 1).organ == "ZUS"


def test_schemat_przekazany_zakonczony_potwierdzenie_dostepne(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(conn, monkeypatch, schematy=(_schemat(1, przekazano=date(2027, 1, 10)),))

    sprawa = _sprawa(wynik, RodzajSprawy.SCHEMAT, 1)
    assert (sprawa.stan, sprawa.otwarta) == (StanSprawy.ZAKONCZONA, False)
    assert _czynnosc(sprawa, "ordynacja.mdr_potwierdzenie").blokada == ""
    assert _czynnosc(sprawa, "ordynacja.mdr_przekazano").blokada == BLOKADA_PRZEKAZANA
    assert _czynnosc(sprawa, "ordynacja.mdr_wycofaj").blokada == BLOKADA_PRZEKAZANA


def test_schemat_nieprzekazany_ma_termin_i_blokady_przed_przekazaniem(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(conn, monkeypatch, schematy=(_schemat(1, nsp="NSP-1"),))

    sprawa = _sprawa(wynik, RodzajSprawy.SCHEMAT, 1)
    assert sprawa.opis == "Schemat podatkowy, NSP NSP-1"
    assert (sprawa.stan, sprawa.termin) == (StanSprawy.OTWARTA, date(2027, 1, 31))
    assert _czynnosc(sprawa, "ordynacja.mdr_potwierdzenie").blokada == BLOKADA_NIE_PRZEKAZANA
    assert _czynnosc(sprawa, "ordynacja.mdr_popraw").blokada == BLOKADA_NIE_PRZEKAZANA
    assert _czynnosc(sprawa, "ordynacja.mdr_przekazano").blokada == ""
    assert _czynnosc(sprawa, "ordynacja.mdr_wycofaj").blokada == ""


def test_pelnomocnictwa_dzien_zrodla_i_stan_otwarta_bez_konca(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    dni_zrodla: list[date] = []

    def czynne(k: Kontekst, dzien: date) -> tuple[Pelnomocnictwo, ...]:
        dni_zrodla.append(dzien)
        return (_pelnomocnictwo(1, skutek_do=DZIS), _pelnomocnictwo(2, skutek_do=None))

    monkeypatch.setattr(usluga_pelnomocnictwo, "pelnomocnictwa", czynne)
    monkeypatch.setattr(usluga_pisma, "pisma", lambda k: ())
    monkeypatch.setattr(usluga_postepowania, "lista_postepowan", lambda k, p: ListaPostepowan(wiersze=(), uwagi=()))
    monkeypatch.setattr(usluga_decyzja, "decyzje", lambda k: WynikDecyzji(wiersze=(), uwagi=()))
    monkeypatch.setattr(usluga_interpretacja, "interpretacje", lambda k: ())
    monkeypatch.setattr(usluga_mdr, "mdr", lambda k: ())

    wynik = usluga_sprawy_urzedowe.sprawy_urzedowe(_kontekst(conn), PokazSprawyUrzedowe())

    assert dni_zrodla == [DZIS]
    assert [(s.wpis_id, s.stan, s.termin) for s in wynik.wiersze] == [
        (1, StanSprawy.OTWARTA, DZIS),
        (2, StanSprawy.OTWARTA, None),
    ]


def test_pelnomocnictwo_z_terminem_przed_dzis_nie_jest_po_terminie(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pelnomocnictwa=(_pelnomocnictwo(1, skutek_do=date(2027, 1, 19)),),
    )

    sprawa = _sprawa(wynik, RodzajSprawy.PELNOMOCNICTWO, 1)
    assert (sprawa.stan, sprawa.otwarta) == (StanSprawy.OTWARTA, True)


def test_interpretacja_otwarta_z_terminem_i_zakonczona_bez_uzupelnienia(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        interpretacje=(_interpretacja(1, otwarta=True), _interpretacja(2, otwarta=False)),
    )

    otwarta = _sprawa(wynik, RodzajSprawy.INTERPRETACJA, 1)
    zamknieta = _sprawa(wynik, RodzajSprawy.INTERPRETACJA, 2)
    assert (otwarta.stan, otwarta.termin) == (StanSprawy.OTWARTA, date(2027, 3, 1))
    assert _czynnosc(otwarta, "ordynacja.interpretacja_uzupelnij").blokada == ""
    assert _czynnosc(zamknieta, "ordynacja.interpretacja_uzupelnij").blokada == BLOKADA_ZAKONCZONA
    assert _czynnosc(zamknieta, "ordynacja.interpretacja_zamknij").blokada == BLOKADA_ZAKONCZONA
    assert _czynnosc(zamknieta, "ordynacja.interpretacja_wycofaj").blokada == ""


def test_zrodlo_odmawia_pozostale_wiersze_zostaja(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)),),
        interpretacje_blad=Odmowa("ordynacja.interpretacja_nieznana", "Nie można pokazać wniosków.", "Spróbuj później."),
    )

    assert [(n.id, n.rodzaj, n.powod.kod) for n in wynik.niesprawdzone] == [
        (1, RodzajSprawy.INTERPRETACJA, "ordynacja.interpretacja_nieznana"),
    ]
    assert [s.rodzaj for s in wynik.wiersze] == [RodzajSprawy.PISMO]
    assert LiczbaRodzaju(RodzajSprawy.INTERPRETACJA, 0, 0) in wynik.liczby
    assert wynik.uwagi == ("Lista może być niepełna.",)


def test_zrodlo_zawodzi_kod_bez_danych_firmy_i_slad_w_logu(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR)
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)),),
        decyzje_blad=RuntimeError("PESEL 00000000000 w treści wyjątku"),
    )

    assert len(wynik.niesprawdzone) == 1
    powod = wynik.niesprawdzone[0].powod
    assert (wynik.niesprawdzone[0].rodzaj, powod.kod) == (RodzajSprawy.DECYZJA, KOD_MODUL_BLAD)
    assert "PESEL" not in powod.komunikat
    assert [s.rodzaj for s in wynik.wiersze] == [RodzajSprawy.PISMO]
    assert any(r.levelno == logging.ERROR and r.exc_info is not None for r in caplog.records)


def test_kazda_czynnosc_ma_operacje_w_rejestrze_i_pole_w_poleceniu(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = _uruchom(
        conn,
        monkeypatch,
        pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)), _pismo(2, odpowiedz_do=None, zalatwiono=date(2027, 1, 5))),
        postepowania=(
            _postepowanie(1, rodzaj=RodzajPostepowania.KONTROLA),
            _postepowanie(2, rodzaj=RodzajPostepowania.UNIKANIE, zakonczono=date(2027, 1, 10)),
        ),
        decyzje=(_decyzja(1),),
        interpretacje=(_interpretacja(1),),
        schematy=(_schemat(1, przekazano=date(2027, 1, 10)),),
        pelnomocnictwa=(_pelnomocnictwo(1, skutek_do=None),),
    )

    sprawdzone = 0
    for sprawa in wynik.wiersze:
        for czynnosc in sprawa.czynnosci:
            op = REJESTR.operacja(czynnosc.operacja)
            if czynnosc.pole:
                assert czynnosc.pole in typy_pol(op.polecenie)
            sprawdzone += 1
    assert sprawdzone > 0


def test_operacja_sprawy_urzedowe_jest_odczytem_z_ekranem() -> None:
    op = REJESTR.operacja("ordynacja.sprawy")

    assert op.skutek is Skutek.ODCZYT
    assert op.ekran == "/sprawy"
    assert op.menu is None
