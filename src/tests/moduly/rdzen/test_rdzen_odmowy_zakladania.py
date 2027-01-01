"""Odmowy zakładania i aktualizacji firmy: każda ma kod, komunikat i zostawia dysk bez zmian."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import AktualizujBaze, OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza import wykonanie as wykonania
from eliczydlo.silnik.firma import Forma, Ksiega, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
ZEGAR = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))


def _program(katalog_danych: Path, config: Path | None = None, id_polecenia: str | None = None) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=config,
        zegar=ZEGAR,
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=id_polecenia,
    )


def _polecenie(katalog: Path, **zmiany: object) -> ZalozFirme:
    bazowe = ZalozFirme(
        nip=NIP,
        nazwa="Firma przykładowa",
        forma=Forma.JDG,
        opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=date(2027, 1, 1),
        katalog=str(katalog),
    )
    return replace(bazowe, **zmiany)


@pytest.fixture
def firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Kontekst]:
    podmien_gotowe(monkeypatch)
    katalog = tmp_path / "firma"
    usluga.firma_zaloz(_program(tmp_path), _polecenie(katalog))
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    k = replace(kontekst_testowy(conn), zegar=ZEGAR, config=katalog / "config.toml")
    yield k
    conn.close()


def test_nazwa_pusta_odmawia_bez_katalogu(tmp_path: Path) -> None:
    katalog = tmp_path / "firma"

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(_program(tmp_path), _polecenie(katalog, nazwa="   "))

    assert blad.value.kod == "rdzen.nazwa_pusta"
    assert blad.value.komunikat == "Firma nie ma nazwy."
    assert blad.value.pole == "nazwa"
    assert not katalog.exists()


def test_zestaw_nieobslugiwany_odmawia_bez_katalogu(tmp_path: Path) -> None:
    # Ryczałt z KPiR nie jest w DOPUSZCZALNE, więc program odmawia, a nie przepisuje księgi na inną.
    katalog = tmp_path / "firma"
    polecenie = _polecenie(katalog, opodatkowanie=OpodatkowanieNowejFirmy.RYCZALT, ksiega=Ksiega.KPIR)

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(_program(tmp_path), polecenie)

    assert blad.value.kod == "rdzen.zestaw_nieobslugiwany"
    assert blad.value.pole == "opodatkowanie"
    assert not katalog.exists()


# Opodatkowanie, którego żaden układ DOPUSZCZALNE nie ma dla tej formy, odmawia na polu Opodatkowanie, zanim dojdzie do księgi.
# Spółka cywilna nie ma wtedy pola Księga, więc prośba o księgę byłaby na ekranie niewidoczna.
@pytest.mark.parametrize(
    ("forma", "opodatkowanie", "dopuszczalne"),
    [
        (Forma.JDG, OpodatkowanieNowejFirmy.CIT, "Skala podatkowa, Podatek liniowy, Ryczałt"),
        (Forma.JDG, OpodatkowanieNowejFirmy.CIT_ESTONSKI, "Skala podatkowa, Podatek liniowy, Ryczałt"),
        (Forma.JDG, OpodatkowanieNowejFirmy.U_WSPOLNIKOW, "Skala podatkowa, Podatek liniowy, Ryczałt"),
        (Forma.SPOLKA_CYWILNA, OpodatkowanieNowejFirmy.SKALA, "U wspólników"),
        (Forma.SPOLKA_CYWILNA, OpodatkowanieNowejFirmy.LINIOWY, "U wspólników"),
        (Forma.SPOLKA_CYWILNA, OpodatkowanieNowejFirmy.RYCZALT, "U wspólników"),
        (Forma.SPOLKA_CYWILNA, OpodatkowanieNowejFirmy.CIT, "U wspólników"),
        (Forma.SPOLKA_CYWILNA, OpodatkowanieNowejFirmy.CIT_ESTONSKI, "U wspólników"),
        (Forma.SPOLKA_ZOO, OpodatkowanieNowejFirmy.SKALA, "CIT, CIT estoński"),
        (Forma.SPOLKA_ZOO, OpodatkowanieNowejFirmy.LINIOWY, "CIT, CIT estoński"),
        (Forma.SPOLKA_ZOO, OpodatkowanieNowejFirmy.RYCZALT, "CIT, CIT estoński"),
        (Forma.SPOLKA_ZOO, OpodatkowanieNowejFirmy.U_WSPOLNIKOW, "CIT, CIT estoński"),
    ],
)
def test_opodatkowanie_bez_ukladu_formy_odmawia_na_opodatkowaniu(
    tmp_path: Path, forma: Forma, opodatkowanie: OpodatkowanieNowejFirmy, dopuszczalne: str
) -> None:
    katalog = tmp_path / "firma"
    polecenie = _polecenie(katalog, forma=forma, opodatkowanie=opodatkowanie)

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(_program(tmp_path), polecenie)

    assert blad.value.kod == "rdzen.zestaw_nieobslugiwany"
    assert blad.value.pole == "opodatkowanie"
    assert blad.value.komunikat == (
        f"Program nie zakłada firmy z tym opodatkowaniem. Dopuszczalne opodatkowania tej formy: {dopuszczalne}."
    )
    assert not katalog.exists()


def test_spolka_cywilna_u_wspolnikow_bez_ksiegi_prosi_o_ksiege(tmp_path: Path) -> None:
    katalog = tmp_path / "firma"
    polecenie = _polecenie(
        katalog, forma=Forma.SPOLKA_CYWILNA, opodatkowanie=OpodatkowanieNowejFirmy.U_WSPOLNIKOW
    )

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(_program(tmp_path), polecenie)

    assert (blad.value.kod, blad.value.pole) == ("rdzen.ksiega_brak", "ksiega")
    assert not katalog.exists()


def test_brak_firmy_odmawia_przy_aktualizacji(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.baza_aktualizuj(_program(tmp_path), AktualizujBaze())

    assert blad.value.kod == "rdzen.brak_firmy"
    assert blad.value.komunikat == "Nie wskazano firmy."


def test_brak_bazy_odmawia_przy_aktualizacji(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")

    with pytest.raises(Odmowa) as blad:
        usluga.baza_aktualizuj(_program(tmp_path, config), AktualizujBaze())

    assert blad.value.kod == "rdzen.brak_bazy"


def test_slad_aktualizacji_z_innym_wykonaniem_odmawia_inne_dane(firma: Kontekst) -> None:
    # Ten sam identyfikator polecenia jest już zapisany przez inną operację, więc aktualizacja nie przejmuje go.
    conn = otworz(firma.config.parent / NAZWA_NOWEJ_BAZY)
    try:
        with transakcja(conn):
            wykonania.zapisz_program(
                conn,
                id_polecenia=ID_POLECENIA_TESTOWY,
                operacja="rdzen.kopia_zrob",
                wejscie="CLI",
                osoba="Test",
                dane_json="{}",
                wynik_json="{}",
                teraz=ZEGAR.teraz(),
            )
    finally:
        conn.close()

    with pytest.raises(Odmowa) as blad:
        usluga.baza_aktualizuj(
            _program(firma.config.parent, firma.config, ID_POLECENIA_TESTOWY), AktualizujBaze()
        )

    assert blad.value.kod == "operacje.inne_dane"
