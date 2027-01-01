"""`klienci/formularze_faktury.py` — napisy formularza -> `DaneFaktury`
.

Dwie rzeczy do udowodnienia:

1. Funkcje wspólne odmawiają zamiast zgadywać (reguła 5), nazywają pole
   w komunikacie i robią to ZANIM faktura dostanie numer.
2. Ten sam zestaw napisów daje IDENTYCZNE `DaneFaktury` z wiersza
   poleceń (`faktury wystaw` przez `main`) i z funkcji wspólnej —
   rozjazd okno/CLI/strona był przyczyną powstania tego modułu.
   `--termin` trafia do `DaneFaktury.termin_platnosci` (i do XML FA(3)),
   a bez flagi elementu `Platnosc/TerminPlatnosci` nie ma.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import BladFormularzaFakturyError, KonfiguracjaError
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, PozycjaFaktury, dzien_kursu_vat
from eliczydlo.klienci.formularze_faktury import (
    PolaFaktury,
    WierszPozycji,
    pozycje_z_wierszy,
    przygotuj_dane_faktury,
    sprzedawca_z_konfiguracji,
)
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja, ksiegi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_WIERSZ = WierszPozycji(nazwa="Usługa", ilosc="1", jm="szt", cena_netto="1 000,00", stawka_vat="23")

def _pola(**zmiany: object) -> PolaFaktury:
    pola = PolaFaktury(
        jst="nie", gv="nie",
        data_wystawienia="2027-03-10",
        data_sprzedazy="2027-03-10",
        miejsce_wystawienia="Gdańsk",
        sprzedawca_nip=NIP_TESTOWY,
        sprzedawca_nazwa="Testowa",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="80-000 Gdańsk",
        nabywca_nip="1111111111",
        nabywca_nazwa="Kontrahent Testowy",
        nabywca_adres_l1="ul. Nabywcy 2",
        nabywca_adres_l2="80-002 Gdańsk",
        tryb_vat="vat",
    )
    return replace(pola, **zmiany)  # type: ignore[arg-type]

# --- pozycje -----------------------------------------------------------

def test_pozycja_z_przecinkiem_spacja_tysiecy_i_przycinaniem() -> None:
    wiersz = WierszPozycji(
        nazwa="  Usługa  ", ilosc="2,5", jm=" godz ", cena_netto="1 234,56", stawka_vat="23"
    )
    (poz,) = pozycje_z_wierszy([wiersz])
    assert poz == PozycjaFaktury(
        nazwa="Usługa", ilosc=Decimal("2.5"), jm="godz", cena_netto=Decimal("1234.56"), stawka_vat="23"
    )
    assert isinstance(poz.cena_netto, Decimal)

@pytest.mark.parametrize(
    ("wartosc", "oczekiwane"),
    [(None, False), (False, False), (True, True), ("tak", True), ("TRUE", True), ("1", True),
     ("nie", False), ("0", False), (" false ", False)],
)
def test_zalacznik_15_przyjmuje_bool_i_napisy(wartosc, oczekiwane) -> None:
    (poz,) = pozycje_z_wierszy([replace(_WIERSZ, zalacznik_15=wartosc)])
    assert poz.zalacznik_15 is oczekiwane

def test_zalacznik_15_inny_napis_to_odmowa_z_nazwa_pola() -> None:
    with pytest.raises(BladFormularzaFakturyError, match="załącznika nr 15") as e:
        pozycje_z_wierszy([replace(_WIERSZ, zalacznik_15="moze")])
    assert e.value.pozycja == 1
    assert e.value.pole == "załącznik 15"
    assert "ZALACZNIK_15" not in str(e.value)

@pytest.mark.parametrize("zla", ["NaN", "Infinity", "-Infinity", "abc", "1,2,3", ""])
@pytest.mark.parametrize("pole", ["ilosc", "cena_netto"])
def test_liczba_nieskonczona_nan_albo_smieci_to_odmowa_nie_wyjatek_decimal(pole, zla) -> None:
    """`NaN` dawał `decimal.InvalidOperation` (nie `ValueError`) — ani CLI,
    ani okno go nie łapały."""
    with pytest.raises(BladFormularzaFakturyError):
        pozycje_z_wierszy([replace(_WIERSZ, **{pole: zla})])

def test_odmowa_liczby_nazywa_pozycje_i_pole() -> None:
    with pytest.raises(BladFormularzaFakturyError, match="Pozycja 2, pole „ilość”.*liczbą"):
        pozycje_z_wierszy([_WIERSZ, replace(_WIERSZ, ilosc="abc")])


def test_oss_stawka_panstwa_odmawia_pod_swoja_nazwa_pola() -> None:
    # Stawka państwa nie niesie pola `oss`, bo wtedy wiersz poleceń pokazałby `oss-rodzaj`, a błąd jest w stawce.
    wiersz = replace(_WIERSZ, oss_rodzaj="wsto", oss_stawka_panstwa="abc", oss_zrodlo_stawki="art. 1")
    with pytest.raises(BladFormularzaFakturyError) as e:
        pozycje_z_wierszy([wiersz])
    assert e.value.pole == "stawka państwa"
    assert e.value.pozycja == 1


@pytest.mark.parametrize(("stawka", "pole"), [("150", "stawka państwa"), ("0", "stawka państwa")])
def test_oss_stawka_poza_zakresem_odmawia_pod_nazwa_stawki(stawka, pole) -> None:
    wiersz = replace(_WIERSZ, oss_rodzaj="wsto", oss_stawka_panstwa=stawka, oss_zrodlo_stawki="art. 1")
    with pytest.raises(BladFormularzaFakturyError) as e:
        pozycje_z_wierszy([wiersz])
    assert e.value.pole == pole


def test_oss_zrodlo_za_dlugie_odmawia_pod_nazwa_zrodla() -> None:
    wiersz = replace(_WIERSZ, oss_rodzaj="wsto", oss_stawka_panstwa="21", oss_zrodlo_stawki="x" * 513)
    with pytest.raises(BladFormularzaFakturyError) as e:
        pozycje_z_wierszy([wiersz])
    assert e.value.pole == "źródło stawki"


def test_oss_rodzaj_nieznany_odmawia_pod_nazwa_oss() -> None:
    wiersz = replace(_WIERSZ, oss_rodzaj="zly", oss_stawka_panstwa="21", oss_zrodlo_stawki="art. 1")
    with pytest.raises(BladFormularzaFakturyError) as e:
        pozycje_z_wierszy([wiersz])
    assert e.value.pole == "oss"

@pytest.mark.parametrize("pole", ["nazwa", "jm"])
def test_pusta_nazwa_albo_jednostka_to_odmowa(pole) -> None:
    with pytest.raises(BladFormularzaFakturyError):
        pozycje_z_wierszy([replace(_WIERSZ, **{pole: "  "})])

@pytest.mark.parametrize(
    "zmiana",
    [{"ilosc": "0"}, {"ilosc": "-1"}, {"cena_netto": "-5"}, {"stawka_vat": "22"}],
)
def test_blad_domenowy_pozycji_to_ten_sam_typ_bledu(zmiana) -> None:
    """Wcześniej surowy `ValueError` z `PozycjaFaktury` — okno łapało tylko
    `NieprawidloweDaneError`, więc ilość 0 wywalała wyjątek w slocie."""
    with pytest.raises(BladFormularzaFakturyError) as e:
        pozycje_z_wierszy([_WIERSZ, replace(_WIERSZ, **zmiana)])
    assert e.value.pozycja == 2

def test_brak_pozycji_to_odmowa() -> None:
    with pytest.raises(BladFormularzaFakturyError, match="co najmniej jedną pozycję"):
        pozycje_z_wierszy([])

def test_pomijanie_pustych_wierszy_dotyczy_tylko_nietknietych() -> None:
    pusty = WierszPozycji(nazwa="", ilosc="1", jm="szt", cena_netto="0,00", stawka_vat="zw")
    (poz,) = pozycje_z_wierszy([pusty, _WIERSZ, pusty], pomijaj_puste=True)
    assert poz.nazwa == "Usługa"
    # bez flagi (wiersz poleceń) pusta nazwa jest odmową, nie pominięciem
    with pytest.raises(BladFormularzaFakturyError, match="nazwa"):
        pozycje_z_wierszy([pusty, _WIERSZ])
    # wiersz z ceną i bez nazwy nie jest „pusty” — nie wolno go zgubić po cichu
    z_cena = replace(pusty, cena_netto="500,00")
    with pytest.raises(BladFormularzaFakturyError, match="Pozycja 1, pole „nazwa”"):
        pozycje_z_wierszy([z_cena, _WIERSZ], pomijaj_puste=True)

def test_same_puste_wiersze_to_brak_pozycji() -> None:
    pusty = WierszPozycji(nazwa="", ilosc="1", jm="szt", cena_netto="", stawka_vat="zw")
    with pytest.raises(BladFormularzaFakturyError, match="co najmniej jedną pozycję"):
        pozycje_z_wierszy([pusty], pomijaj_puste=True)

# --- nagłówek ----------------------------------------------------------

def test_przygotuj_buduje_dane_z_napisow() -> None:
    pozycje = pozycje_z_wierszy([_WIERSZ])
    zbuduj = przygotuj_dane_faktury(_pola(miejsce_wystawienia="  Gdańsk  ", termin_platnosci="2027-04-09"), pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2027)
    dane = zbuduj("FS/1/2027")
    assert dane.numer == "FS/1/2027"
    assert dane.data_wystawienia == date(2027, 3, 10)
    assert dane.miejsce_wystawienia == "Gdańsk"
    assert dane.termin_platnosci == date(2027, 4, 9)
    assert dane.nabywca.nip == "1111111111"
    assert dane.pozycje == pozycje

def test_usluga_okresowa_bez_jawnej_daty_sprzedazy_odmawia_przed_numerem() -> None:
    """Przychód w KPiR usługi okresowej powstaje na koniec okresu: pusta data to odmowa, a nie dzisiejsza data."""
    pozycje = pozycje_z_wierszy([_WIERSZ])
    for pusta in (None, "", "  "):
        with pytest.raises(BladFormularzaFakturyError, match="wymaga jawnej daty sprzedaży"):
            przygotuj_dane_faktury(
                _pola(data_sprzedazy=pusta, usluga_okresowa=True), pozycje, rok_rozpoczecia_dzialalnosci=2027
            )

def test_zwykla_faktura_bez_daty_sprzedazy_ma_date_wystawienia() -> None:
    """Zwykła faktura: pusta data sprzedaży to data wystawienia (jak w CLI), a nie odmowa."""
    pozycje = pozycje_z_wierszy([_WIERSZ])
    dane = przygotuj_dane_faktury(
        _pola(data_sprzedazy=None), pozycje, rok_rozpoczecia_dzialalnosci=2027
    )("FS/1/2027")
    assert dane.data_sprzedazy == date(2027, 3, 10)
    assert dane.usluga_okresowa is False

def test_usluga_okresowa_z_jawna_data_sprzedazy_przechodzi() -> None:
    pozycje = pozycje_z_wierszy([_WIERSZ])
    dane = przygotuj_dane_faktury(
        _pola(data_sprzedazy="2027-03-31", usluga_okresowa=True), pozycje, rok_rozpoczecia_dzialalnosci=2027
    )("FS/2/2027")
    assert dane.data_sprzedazy == date(2027, 3, 31)
    assert dane.usluga_okresowa is True

def test_termin_pusty_albo_brak_to_brak_terminu_a_nie_dzis() -> None:
    pozycje = pozycje_z_wierszy([_WIERSZ])
    for termin in (None, "", "  "):
        dane = przygotuj_dane_faktury(_pola(termin_platnosci=termin), pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2027)("X")
        assert dane.termin_platnosci is None

@pytest.mark.parametrize(
    ("zmiana", "pole"),
    [
        ({"miejsce_wystawienia": " "}, "miejsce wystawienia"),
        ({"sprzedawca_nip": ""}, "NIP sprzedawcy"),
        ({"sprzedawca_nazwa": ""}, "nazwa sprzedawcy"),
        ({"sprzedawca_adres_l1": ""}, "adres sprzedawcy, linia 1"),
        ({"sprzedawca_adres_l2": ""}, "adres sprzedawcy, linia 2"),
        ({"nabywca_nip": ""}, "NIP nabywcy"),
        ({"nabywca_nazwa": ""}, "nazwa nabywcy"),
        ({"nabywca_adres_l1": ""}, "adres nabywcy, linia 1"),
        ({"nabywca_adres_l2": ""}, "adres nabywcy, linia 2"),
        ({"data_wystawienia": ""}, "data wystawienia"),
        ({"data_sprzedazy": "10.03.2027"}, "data sprzedaży"),
        ({"data_wystawienia": "20270310"}, "data wystawienia"),
        ({"termin_platnosci": "24.03.2027"}, "termin płatności"),
        ({"tryb_vat": "inny"}, "tryb VAT"),
        ({"nabywca_nazwa": "x" * 513}, "nazwa nabywcy"),
    ],
)
def test_brak_albo_zle_pole_naglowka_to_odmowa_z_nazwa_pola(zmiana, pole) -> None:
    pozycje = pozycje_z_wierszy([_WIERSZ])
    with pytest.raises(BladFormularzaFakturyError) as e:
        przygotuj_dane_faktury(_pola(**zmiana), pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2027)
    assert e.value.pole == pole
    assert pole in str(e.value)

def test_zla_data_mowi_o_formacie_rrrr_mm_dd() -> None:
    with pytest.raises(BladFormularzaFakturyError, match="RRRR-MM-DD"):
        przygotuj_dane_faktury(_pola(termin_platnosci="24.03.2027"), pozycje_z_wierszy([_WIERSZ]), rok_rozpoczecia_dzialalnosci=lambda: 2027)

def test_stawka_niezgodna_z_trybem_vat_odmawia_przed_numerem() -> None:
    """`DaneFaktury.__post_init__` odmawiał dopiero w `zbuduj_dane(numer)`,
    czyli po rezerwacji numeru. Teraz odmowa pada przy przygotowaniu."""
    pozycje = pozycje_z_wierszy([replace(_WIERSZ, stawka_vat="23")])
    with pytest.raises(BladFormularzaFakturyError, match="zwolniony_113"):
        przygotuj_dane_faktury(_pola(tryb_vat="zwolniony_113"), pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2027)

def test_sprzedawca_z_konfiguracji_odmawia_przy_braku_nazwy() -> None:
    class _CfgBezNazwy:
        firma_nip = NIP_TESTOWY

        @property
        def firma_nazwa(self) -> str:
            raise KonfiguracjaError("[firma] nazwa jest pusta")

    with pytest.raises(BladFormularzaFakturyError, match="sprzedawca"):
        sprzedawca_z_konfiguracji(_CfgBezNazwy())  # type: ignore[arg-type]

# --- ten sam zestaw napisów: CLI == funkcja wspólna --------------------

_NAGLOWEK_CLI = (
    "faktury", "wystaw",
    "--rok", "2027",
    "--data", "2027-03-10",
    "--data-sprzedazy", "2027-03-09",
    "--miejsce", "Gdańsk",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "80-000 Gdańsk",
    "--nip", "1111111111",
    "--nazwa", "Kontrahent Testowy",
    "--adres-l1", "ul. Nabywcy 2",
    "--adres-l2", "80-002 Gdańsk",
    "--pozycja", 'nazwa=Roboty ilosc=2 jm=godz cena=80.00 vat=23 zalacznik15=tak',
    "--pozycja", "Materiał:1:kpl:5000.50:23",
    "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
    "--usluga-budowlana",
    "--tryb", "offline",
)

def _config(katalog: Path, forma: str) -> Path:
    if forma == "jdg":
        katalog.mkdir(parents=True, exist_ok=True)
        (katalog / "dane").mkdir()
        plik = katalog / "config.toml"
        plik.write_text(
            f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
            f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
            "[podatnik]\n"
            'imie = "Jan"\nnazwisko = "Kowalski"\n'
            'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
            "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
            '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
            'biezace = "biezace"\n'
            '[ksef]\nsrodowisko_domyslne = "test"\n'
            '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
            encoding="utf-8",
        )
        return plik
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    ).plik_config

@pytest.fixture
def przechwyt(request, tmp_path, monkeypatch):
    """Uruchamia `faktury wystaw` przez `main` i zwraca `DaneFaktury`,
    które CLI zbudowało (wywołanie `zbuduj_dane(numer)` przechwycone w
    kompozycji toru; kompozycja odmawia, żeby nic nie szło do KSeF)."""
    forma = request.param
    plik = _config(tmp_path / forma, forma)
    zlapane: list = []

    def _lapacz(cfg, conn, zbuduj_dane, **kw):
        zlapane.append(zbuduj_dane)
        raise faktury_wystaw.FakturyError("przechwycono")

    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", _lapacz)
    monkeypatch.setattr(ksiegi_dokumenty, "wystaw_zadekretuj_i_zasil_rejestr", _lapacz)

    def uruchom(*dodatkowe: str) -> DaneFaktury:
        zlapane.clear()
        kod = main(["--config", str(plik), *_NAGLOWEK_CLI, *dodatkowe])
        assert kod == 1 and len(zlapane) == 1, "CLI nie doszło do kompozycji wystawienia"
        return zlapane[0]("FS/7/2027")

    return uruchom

def test_art19a_bez_terminu_platnosci_odmawia_przed_numerem() -> None:
    """C075#3: usługa z art. 19a ust. 5 pkt 4 bez terminu płatności. Obowiązek VAT z upływu terminu
    (ust. 7) nie ma wtedy daty, więc program odmawia przed rezerwacją numeru i nie zgaduje."""
    pozycje = pozycje_z_wierszy([_WIERSZ])
    with pytest.raises(BladFormularzaFakturyError):
        przygotuj_dane_faktury(
            _pola(usluga_art19a_5pkt4=True, termin_platnosci=None),
            pozycje,
            rok_rozpoczecia_dzialalnosci=lambda: 2026,
        )


def test_art19a_bez_okresu_odmawia_przed_numerem() -> None:
    """Usługa z art. 19a ust. 5 pkt 4 bez jawnego okresu rozliczeniowego: `przygotuj_dane_faktury` odmawia przed
    rezerwacją numeru, bo program nie wyprowadza okresu z daty sprzedaży."""
    pozycje = pozycje_z_wierszy([_WIERSZ])
    with pytest.raises(BladFormularzaFakturyError, match="okresu"):
        przygotuj_dane_faktury(
            _pola(usluga_art19a_5pkt4=True, termin_platnosci="2026-10-30", okres_od=None, okres_do=None),
            pozycje,
            rok_rozpoczecia_dzialalnosci=2026,
        )


def test_najem_flaga_wchodzi_do_danych_i_kurs_vat_idzie_z_obowiazku() -> None:
    """Najem wystawiony 28.09.2026 (poniedziałek), sprzedaż 31.10.2026 (sobota), termin 30.10.2026.
    Art. 19a ust. 5 pkt 4: obowiązek VAT z wystawienia, czyli 28.09, a kurs z dnia roboczego przed nim,
    czyli piątek 25.09. Bez flagi obowiązek to data sprzedaży 31.10, ale faktura wystawiona 28.09 jest przed
    nim, więc kurs idzie z dnia wystawienia (art. 31a ust. 2): znów 25.09. Bez poprawki
    konstruktor `PolaFaktury` nie zna pola i test pada już na `_pola`."""
    pozycje = pozycje_z_wierszy([_WIERSZ])
    pola = _pola(
        data_wystawienia="2026-09-28",
        data_sprzedazy="2026-10-31",
        usluga_art19a_5pkt4=True,
        termin_platnosci="2026-10-30",
        okres_od="2026-10-01",
        okres_do="2026-10-31",
    )
    dane = przygotuj_dane_faktury(pola, pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2026)("FS/1/2026")
    assert dane.usluga_art19a_5pkt4 is True
    assert dzien_kursu_vat(
        dane.data_sprzedazy,
        dane.data_wystawienia,
        usluga_budowlana=False,
        nabywca_rodzaj_id=dane.nabywca.rodzaj_id,
        usluga_art19a_5pkt4=True,
        termin_platnosci=dane.termin_platnosci,
    ) == date(2026, 9, 25)
    assert dzien_kursu_vat(
        dane.data_sprzedazy,
        dane.data_wystawienia,
        usluga_budowlana=False,
        nabywca_rodzaj_id=dane.nabywca.rodzaj_id,
    ) == date(2026, 9, 25)


def _dane_ze_wspolnej(*, termin: str | None) -> DaneFaktury:
    pozycje = pozycje_z_wierszy(
        [
            WierszPozycji("Roboty", "2", "godz", "80.00", "23", zalacznik_15="tak"),
            WierszPozycji("Materiał", "1", "kpl", "5000.50", "23"),
        ]
    )
    pola = _pola(
        data_sprzedazy="2027-03-09",
        usluga_budowlana=True,
        termin_platnosci=termin,
    )
    return przygotuj_dane_faktury(pola, pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2027)("FS/7/2027")

def _bez_nazwy_sprzedawcy(dane: DaneFaktury) -> DaneFaktury:
    """Nazwa sprzedawcy to jedyna wartość spoza napisów formularza (idzie
    z configu podmiotu) — wyrównujemy ją, żeby porównać resztę."""
    return replace(dane, sprzedawca=replace(dane.sprzedawca, nazwa=""))

@pytest.mark.parametrize("przechwyt", ["jdg", "sp_zoo"], indirect=True)
def test_cli_i_funkcja_wspolna_daja_identyczne_dane_faktury(przechwyt) -> None:
    """Ten sam zestaw napisów -> identyczne `DaneFaktury` z CLI i z funkcji
    wspólnej, w obu torach ksiąg. `--termin` trafia do
    `DaneFaktury.termin_platnosci`, a stamtąd do XML FA(3)
    (`Platnosc/TerminPlatnosci/Termin`) — flaga nie jest po cichu gubiona."""
    z_cli = przechwyt("--termin", "2027-04-09")
    assert z_cli.termin_platnosci == date(2027, 4, 9)
    assert _bez_nazwy_sprzedawcy(z_cli) == _bez_nazwy_sprzedawcy(
        _dane_ze_wspolnej(termin="2027-04-09")
    )
    assert "<Termin>2027-04-09</Termin>" in buduj_fa3(z_cli).decode("utf-8")

@pytest.mark.parametrize("przechwyt", ["jdg"], indirect=True)
def test_cli_bez_terminu_nie_ma_terminu_ani_elementu_w_xml(przechwyt) -> None:
    """Bez `--termin` (tor KPiR) dane i XML są takie jak dziś: XML z CLI
    zmienia się wyłącznie przy podanym `--termin`."""
    z_cli = przechwyt()
    assert z_cli.termin_platnosci is None
    assert _bez_nazwy_sprzedawcy(z_cli) == _bez_nazwy_sprzedawcy(_dane_ze_wspolnej(termin=None))
    assert "TerminPlatnosci" not in buduj_fa3(z_cli).decode("utf-8")

@pytest.mark.parametrize("przechwyt", ["jdg", "sp_zoo"], indirect=True)
def test_cli_zly_termin_to_zdanie_nie_slad_stosu(przechwyt, capsys) -> None:
    with pytest.raises(AssertionError):  # nie doszło do kompozycji: odmowa wcześniej
        przechwyt("--termin", "24.03.2027")
    assert "RRRR-MM-DD" in capsys.readouterr().out


def test_rodzaj_zal15_z_formularza_trafia_do_pozycji_albo_zostaje_nieznany():
    """Towar i usługa z załącznika nr 15 wybrane w formularzu wchodzą do pozycji; brak wyboru to `None`,
    a nie zgadywanie. Wartość 60 000,00 zł netto (2 x 30 000,00) jest sprawdzana przez bramkę JPK_V7K."""
    from eliczydlo.klienci import formularze_faktury

    pozycje = formularze_faktury.pozycje_z_wierszy(
        [
            formularze_faktury.WierszPozycji(
                nazwa="Stal", ilosc="2", jm="szt", cena_netto="30000,00", stawka_vat="23",
                zalacznik_15="tak", towar_zal15="towar",
            ),
            formularze_faktury.WierszPozycji(
                nazwa="Montaż", ilosc="1", jm="usł", cena_netto="100,00", stawka_vat="23",
                zalacznik_15="tak", towar_zal15="usluga",
            ),
            formularze_faktury.WierszPozycji(
                nazwa="Papier", ilosc="1", jm="szt", cena_netto="10,00", stawka_vat="23",
                zalacznik_15="tak", towar_zal15="",
            ),
        ]
    )
    assert [p.towar_zal15 for p in pozycje] == [True, False, None]
    assert pozycje[0].wartosc_netto == Decimal("60000.00")


@pytest.mark.parametrize(
    ("zalacznik_15", "towar_zal15"),
    [
        ("nie", "towar"),  # rodzaj bez załącznika nr 15
        ("tak", "hurtowa"),  # wartość spoza towar/usluga
    ],
)
def test_rodzaj_zal15_odmawia_bez_zalacznika_i_nieznanej_wartosci(zalacznik_15, towar_zal15):
    from eliczydlo.klienci import formularze_faktury

    with pytest.raises(BladFormularzaFakturyError):
        formularze_faktury.pozycje_z_wierszy(
            [
                formularze_faktury.WierszPozycji(
                    nazwa="Stal", ilosc="1", jm="szt", cena_netto="10,00", stawka_vat="23",
                    zalacznik_15=zalacznik_15, towar_zal15=towar_zal15,
                )
            ]
        )


def test_pozycja_faktury_nie_przyjmuje_rodzaju_bez_zalacznika_nr_15():
    with pytest.raises(ValueError):
        PozycjaFaktury(
            nazwa="Stal", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("10.00"),
            stawka_vat="23", zalacznik_15=False, towar_zal15=True,
        )
