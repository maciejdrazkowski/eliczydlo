"""Testy rejestru faktycznych wpłat składki zdrowotnej i zaliczek PIT.

Sedno tego modułu to DWIE różne reguły przypisania wpłaty do roku,
obowiązujące jednocześnie:

* składka zdrowotna — KASOWO, wg dnia obciążenia rachunku (art. 30c
  ust. 2 ustawy o PIT: odliczeniu podlega składka zapłacona w roku
  podatkowym),
* zaliczki PIT — PER OKRES, bo zaliczka za grudzień jest płatna do 20
  stycznia i mimo to należy do rozliczenia roku, którego dotyczy.

Testy poniżej celują głównie w miejsca, gdzie te reguły się rozjeżdżają —
czyli w przełom roku. Kwoty liczone ręcznie, nie testowaną funkcją.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from tests.stare_fikstury import oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wplac(conn, rodzaj, data_wplaty, okres, kwota) -> int:
    return wplaty.zapisz(
        conn,
        rodzaj=rodzaj,
        data_wplaty=data_wplaty,
        okres=okres,
        kwota=Decimal(kwota),
    )


def test_zapisana_wplata_wraca_z_listy_bez_zmiany_kwoty(conn: sqlite3.Connection):
    id_wplaty = _wplac(
        conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 20), "2026-07", "432.54"
    )

    lista = wplaty.lista(conn)

    assert len(lista) == 1
    w = lista[0]
    assert w.id == id_wplaty
    assert w.rodzaj == wplaty.RODZAJ_SKLADKA_ZDROWOTNA
    assert w.data_wplaty == date(2026, 8, 20)
    assert w.okres == "2026-07"
    # Kwota trzymana jako Decimal-w-TEXT, więc ma wrócić co do grosza i bez
    # przejścia przez float po drodze.
    assert w.kwota == Decimal("432.54")


def test_kwota_zerowa_i_ujemna_sa_odrzucane(conn: sqlite3.Connection):
    # Ujemna „wpłata" weszłaby cicho do odliczenia i je zaniżyła — zwrot
    # nadpłaty nie jest wpłatą ze znakiem minus.
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        _wplac(conn, wplaty.RODZAJ_ZALICZKA_PIT, date(2026, 8, 20), "2026-07", "-1.00")
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        _wplac(conn, wplaty.RODZAJ_ZALICZKA_PIT, date(2026, 8, 20), "2026-07", "0")
    assert wplaty.lista(conn) == []


def test_zly_rodzaj_i_zly_okres_daja_komunikat_pod_odbiorce(conn: sqlite3.Connection):
    # "vat" był tu przykładem NIEZNANEGO rodzaju do (migracja 0029) —
    # od tej migracji jest rodzajem znanym (`wplaty.RODZAJ_VAT`), więc
    # przykład zmienia się na coś, co nadal nie jest w `wplaty.RODZAJE`.
    with pytest.raises(NieprawidloweDaneError, match="Nieznany rodzaj"):
        _wplac(conn, "cos_zupelnie_innego", date(2026, 8, 20), "2026-07", "100")
    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM"):
        _wplac(conn, wplaty.RODZAJ_ZALICZKA_PIT, date(2026, 8, 20), "07/2026", "100")
    with pytest.raises(NieprawidloweDaneError, match="od 01 do 12"):
        _wplac(conn, wplaty.RODZAJ_ZALICZKA_PIT, date(2026, 8, 20), "2026-13", "100")


def test_usuniecie_nieistniejacej_wplaty_jest_bledem_nie_cichym_sukcesem(
    conn: sqlite3.Connection,
):
    # Literówka w numerze nie może wyglądać jak udane usunięcie — użytkownik
    # zostałby wtedy z niepoprawionym wpisem i przekonaniem, że go nie ma.
    with pytest.raises(NieprawidloweDaneError, match="numerze 999"):
        wplaty.usun(conn, 999)


def test_usuniecie_istniejacej_wplaty_zdejmuje_ja_z_sum(conn: sqlite3.Connection):
    id_wplaty = _wplac(
        conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 20), "2026-07", "432.54"
    )
    wplaty.usun(conn, id_wplaty)

    assert wplaty.lista(conn) == []
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("0")


def test_kilka_wplat_za_ten_sam_okres_sumuje_sie(conn: sqlite3.Connection):
    # Wpłata częściowa i dopłata to normalny przypadek, nie błąd.
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 20), "2026-07", "200.00")
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 25), "2026-07", "232.54")

    assert wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-07"
    ) == Decimal("432.54")


def test_suma_kasowa_tnie_po_dniu_przelewu_a_nie_po_okresie(conn: sqlite3.Connection):
    # Składka ZA lipiec, ale zapłacona dopiero we wrześniu. Do wyliczenia
    # zaliczki za sierpień nie wolno jej odliczyć — jeszcze nie wyszła z
    # rachunku.
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 9, 30), "2026-07", "432.54")

    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-08"
    ) == Decimal("0")
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-09"
    ) == Decimal("432.54")
    # Pytanie „za lipiec zapłacone?" ma jednak odpowiedź TAK — to jest ta
    # druga reguła, po okresie.
    assert wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-07"
    ) == Decimal("432.54")


def test_przelom_roku_rozdziela_obie_reguly(conn: sqlite3.Connection):
    # Grudzień 2026 zapłacony 20 stycznia 2027.
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2027, 1, 20), "2026-12", "432.54")

    # Kasowo: to jest wydatek roku 2027, nie 2026 — mimo że dotyczy
    # grudnia 2026. Odliczenie za 2026 go nie widzi.
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("0")
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2027, do_miesiaca="2027-01"
    ) == Decimal("432.54")

    # Per okres: należy do 2026 i tak jest widziana przy pytaniu „czy
    # grudzień jest opłacony".
    assert wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("432.54")


def test_sumy_liczone_sa_osobno_dla_kazdego_rodzaju(conn: sqlite3.Connection):
    # Składka i zaliczka idą na DWA różne rachunki (składkowy ZUS i
    # mikrorachunek podatkowy) — zsumowanie ich razem zawyżyłoby odliczenie.
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 20), "2026-07", "432.54")
    _wplac(conn, wplaty.RODZAJ_ZALICZKA_PIT, date(2026, 8, 20), "2026-07", "786.00")

    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("432.54")
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("786.00")


def test_lista_filtruje_po_roku_wplaty_nie_po_roku_okresu(conn: sqlite3.Connection):
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2027, 1, 20), "2026-12", "432.54")

    # Wpłata z 2027 za okres 2026 — na liście roku 2027, nie 2026, bo lista
    # ma pokazywać dokładnie to, co weszło do kasowego wyliczenia.
    assert wplaty.lista(conn, rok=2026) == []
    assert len(wplaty.lista(conn, rok=2027)) == 1


def test_sumy_po_okresach_pokazuja_ktore_miesiace_maja_wplate(conn: sqlite3.Connection):
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 8, 20), "2026-07", "432.54")
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 10, 20), "2026-09", "432.54")

    sumy = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026)

    assert sumy == {"2026-07": Decimal("432.54"), "2026-09": Decimal("432.54")}
    # Sierpień nie ma klucza — i to jest cała odpowiedź na pytanie „za które
    # miesiące nie zapłacono".
    assert "2026-08" not in sumy


# --- RODZAJ_VAT (migracja 0029) ---


def test_rodzaj_vat_jest_w_rodzajach():
    assert wplaty.RODZAJ_VAT == "vat"
    assert wplaty.RODZAJ_VAT in wplaty.RODZAJE
    assert wplaty.RODZAJ_VAT in wplaty.NAZWY_RODZAJOW


def test_wplata_vat_zapisuje_sie_bez_bledu_bazy(conn: sqlite3.Connection):
    """Do migracji 0029 to samo wywołanie kończyło się surowym
    `sqlite3.IntegrityError` z CHECK-u bazy — teraz przechodzi normalnie,
    tak jak dla pozostałych dwóch rodzajów."""
    id_wplaty = _wplac(conn, wplaty.RODZAJ_VAT, date(2026, 9, 25), "2026-08", "230.00")

    wpisy = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_VAT)
    assert len(wpisy) == 1
    assert wpisy[0].id == id_wplaty
    assert wpisy[0].kwota == Decimal("230.00")


def _profil(conn: sqlite3.Connection, *, od: date, forma: str) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def test_forma_wybiera_wplaty_za_okresy_na_tej_formie(conn: sqlite3.Connection):
    # Grudzień 2025 na ryczałcie, styczeń 2026 na liniowym. Składka za grudzień zapłacona 20.01.2026
    # (600 zł) należy do ryczałtu, a za styczeń zapłacona 20.02.2026 (400 zł) do liniowego.
    oznacz_podmiot(conn)
    _profil(conn, od=date(2025, 1, 1), forma="ryczalt")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 1, 20), "2025-12", "600")
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 2, 20), "2026-01", "400")

    def suma(forma):
        return wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12", forma=forma
        )

    assert suma("ryczalt") == Decimal("600")
    assert suma("liniowy") == Decimal("400")
    # Bez formy suma jak dotąd: wszystkie wpłaty roku, bez czytania profilu.
    assert suma(None) == Decimal("1000")


def test_okres_bez_profilu_odmawia_z_przepisem(conn: sqlite3.Connection):
    # Składka za okres sprzed pierwszego profilu: bez formy nie wiadomo, czy wchodzi do odliczenia.
    oznacz_podmiot(conn)
    _profil(conn, od=date(2026, 1, 1), forma="ryczalt")
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2026, 3, 20), "2025-12", "600")
    assert (
        wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
        )
        == Decimal("600")
    )
    with pytest.raises(PodatkiError) as blad:
        wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12", forma="ryczalt"
        )
    assert blad.value.kod == "podatki.brak_profilu"
    assert "art. 11 ust. 1a" in str(blad.value)


def test_nieznana_forma_odmawia(conn: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError, match="Dopuszczalne"):
        wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12", forma="ryczałt"
        )


def test_miesiac_startu_dziala_gdy_profil_zaczyna_sie_w_jego_trakcie(conn: sqlite3.Connection):
    # Działalność od 14.07.2025, profil od tego dnia. Pierwszego lipca profilu nie ma, ale składka za
    # lipiec (zapłacona 20.08) należy do formy działalności od startu, czyli liniowej, i wchodzi do sumy.
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 7, 14),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    _wplac(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, date(2025, 8, 20), "2025-07", "300")
    assert (
        wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2025, do_miesiaca="2025-12", forma="liniowy"
        )
        == Decimal("300")
    )
