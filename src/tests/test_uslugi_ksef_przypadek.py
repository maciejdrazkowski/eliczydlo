"""Testy `uslugi.ksef.zadeklaruj_przypadek_offline` — zmiana przypadku
trybu offline po wystawieniu (art. 106nha ustawy o VAT) i wpis daty
zakończenia przyczyny z komunikatu MF (art. 106ne ust. 1 i 4 ustawy
o VAT).

Dowód od strony bazy: kolumny `offline_przypadek` i
`offline_przypadek_zakonczono` (migracja 0052 i 0053), wpis w
`dziennik_zdarzen` i wyliczony termin dosyłki zmieniają się RAZEM, a
każda odmowa (nieznany przypadek, data z przyszłości, data sprzed
wystawienia, data przy przypadku bez dosyłki, faktura spoza statusu
'offline', polecenie bez niczego) nie zostawia żadnego śladu."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.core import db
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.conftest import oznacz_podmiot

DZISIAJ = date(2026, 8, 29)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dodaj_fakture_offline(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: str,
    status: str = "offline",
    offline_przypadek: str | None = None,
    offline_przypadek_zakonczono: str | None = None,
) -> int:
    """Duplikat małego pomocnika z `test_uslugi_skrzynka.py` — własna
    kopia zamiast importu między plikami testów (ten sam zwyczaj co
    `_wygeneruj_p12` w `test_ksef_dosylka.py`)."""
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, "
        "nabywca_nip, nabywca_nazwa, status, tryb_wystawienia, offline_przypadek, "
        "offline_przypadek_zakonczono) VALUES (?, 2026, ?, ?, '1111111111', "
        "'Gmina Testowa', ?, 'offline', ?, ?)",
        (
            numer,
            int(numer.rsplit("/", 1)[1]),
            data_wystawienia,
            status,
            offline_przypadek,
            offline_przypadek_zakonczono,
        ),
    )
    assert kursor.lastrowid is not None
    return int(kursor.lastrowid)


def _wiersz(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT status, offline_przypadek, offline_przypadek_zakonczono "
        "FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()


def test_zmiana_przypadku_i_data_wchodza_do_bazy_dziennika_i_terminu(conn, kontekst):
    """Deklaracja 'niedostepnosc' z datą zakończenia zapisuje PRZYPADEK
    i datę w kolumnach (migracja 0052 i 0053), zostawia ślad w dzienniku
    (reguła twarda 3) i wylicza termin dosyłki: 27.08.2026 to czwartek,
    więc następny dzień roboczy to piątek 28.08.2026 (art. 106nh ust. 2
    ustawy o VAT)."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )

    wynik = uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura,
        offline_przypadek="niedostepnosc",
        zakonczono=date(2026, 8, 27),
        poczatek=date(2026, 8, 24),
        dzisiaj=DZISIAJ,
    )

    wiersz = _wiersz(conn, faktura)
    assert wiersz["offline_przypadek"] == "niedostepnosc"
    assert wiersz["offline_przypadek_zakonczono"] == "2026-08-27"
    assert wynik.zakonczono == date(2026, 8, 27)
    assert wynik.termin_dosylki == date(2026, 8, 28)

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_offline_przypadek' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert wpis is not None
    assert json.loads(wpis["dane_przed"])["offline_przypadek"] is None
    po = json.loads(wpis["dane_po"])
    assert po["offline_przypadek"] == "niedostepnosc"
    assert po["offline_przypadek_zakonczono"] == "2026-08-27"


def test_druga_deklaracja_przesuwa_bieg_a_komunikat_czysci_date(conn, kontekst):
    """Kolejny komunikat w trakcie terminu przesuwa bieg (art. 106nf
    ust. 5; art. 106nh ust. 3 pkt 1 ustawy o VAT) — druga deklaracja
    nadpisuje datę zakończenia; komunikat w środkach przekazu znosi
    obowiązek dosyłki (art. 106nf ust. 7; art. 106nh ust. 3 pkt 2) —
    zmiana na 'komunikat' czyści datę i zdejmuje wyliczony termin."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-14"
    )
    uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura,
        offline_przypadek="awaria",
        zakonczono=date(2026, 8, 20),
        dzisiaj=DZISIAJ,
    )
    assert _wiersz(conn, faktura)["offline_przypadek_zakonczono"] == "2026-08-20"

    uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,

        kontekst=kontekst,
        faktura_id=faktura,
        zakonczono=date(2026, 8, 25),
        dzisiaj=DZISIAJ,
    )
    assert _wiersz(conn, faktura)["offline_przypadek_zakonczono"] == "2026-08-25"

    wynik = uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura,
        offline_przypadek="komunikat",
        dzisiaj=DZISIAJ,
    )
    wiersz = _wiersz(conn, faktura)
    assert wiersz["offline_przypadek"] == "komunikat"
    assert wiersz["offline_przypadek_zakonczono"] is None
    assert wynik.termin_dosylki is None


def test_odmowa_daty_z_przyszlosci_niczego_nie_zapisuje(conn, kontekst):
    """Komunikat MF o zakończeniu awarii albo niedostępności podaje dzień
    MINIONY (art. 106ne ust. 1 i 4 ustawy o VAT), więc data z przyszłości
    to literówka — odmowa, bez żadnego zapisu."""
    faktura = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/1",
        data_wystawienia="2026-08-24",
        offline_przypadek="awaria",
    )
    with pytest.raises(KsefError, match="przyszłości") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            zakonczono=date(2026, 8, 30),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    assert _wiersz(conn, faktura)["offline_przypadek_zakonczono"] is None


def test_odmowa_daty_przed_wystawieniem(conn, kontekst):
    """Faktura nie mogła powstać przed zakończeniem przyczyny, która ją
    usprawiedliwia — data wcześniejsza niż wystawienie to literówka
    (a literówka w dacie to inny termin dosyłki)."""
    faktura = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/1",
        data_wystawienia="2026-08-24",
        offline_przypadek="awaria",
    )
    with pytest.raises(KsefError, match="wcześniejsza") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            zakonczono=date(2026, 8, 10),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    assert _wiersz(conn, faktura)["offline_przypadek_zakonczono"] is None


def test_odmowa_daty_przy_przypadku_bez_dosylki(conn, kontekst):
    """Data zakończenia ma sens wyłącznie dla 'awaria' i 'niedostepnosc':
    offline24 liczy termin od daty wystawienia (art. 106nda ust. 2
    ustawy o VAT), a 'komunikat' dosyłki nie ma wcale (art. 106ng w zw.
    z art. 106nf ust. 7 i art. 106nha pkt 2) — data dla nich jest
    bezprzedmiotowa i zostaje odmówiona."""
    komunikat = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/1",
        data_wystawienia="2026-08-24",
        offline_przypadek="komunikat",
    )
    with pytest.raises(KsefError, match="wyłącznie") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=komunikat,
            zakonczono=date(2026, 8, 25),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    offline24 = _dodaj_fakture_offline(
        conn, numer="FV/2026/2", data_wystawienia="2026-08-24"
    )
    with pytest.raises(KsefError, match="wyłącznie") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=offline24,
            zakonczono=date(2026, 8, 25),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"


def test_odmowa_nieznanego_przypadku(conn, kontekst):
    """Wartości spoza 'awaria'/'niedostepnosc'/'komunikat' są odmawiane,
    nie interpretowane (reguła twarda 5)."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )
    with pytest.raises(KsefError, match="musi być jednym z") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            offline_przypadek="katastrofa",
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    assert _wiersz(conn, faktura)["offline_przypadek"] is None


def test_odmowa_dla_faktury_nie_offline(conn, kontekst):
    """Deklaracja dotyczy wyłącznie faktur czekających na dosyłkę; na
    fakturze wysłanej i przyjętej niczego nie zmienia."""
    faktura = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/1",
        data_wystawienia="2026-08-24",
        status="przyjeta",
    )
    with pytest.raises(KsefError, match="offline") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            offline_przypadek="awaria",
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"


def test_odmowa_gdy_polecenie_niczego_nie_zmienia(conn, kontekst):
    """Wołanie bez przypadków i bez daty jest odrzucane wprost, żeby
    „nic się nie stało" nie wyglądało jak skuteczna deklaracja."""
    faktura = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/1",
        data_wystawienia="2026-08-24",
        offline_przypadek="awaria",
    )
    with pytest.raises(KsefError, match="niczego nie zmienia") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst, faktura_id=faktura, dzisiaj=DZISIAJ
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"


def test_pomylka_komunikat_cofa_sie_do_offline24_z_terminem_od_wystawienia(conn, kontekst):
    """Pomyłkowy komunikat da się cofnąć do offline24: przypadek w kolumnie znika (NULL), a termin dosyłki wraca
    do następnego dnia roboczego po wystawieniu. Ręcznie: wystawienie 10.03.2027 (środa), więc termin to 11.03.2027
    (czwartek). Przed poprawką offline24 odmawia zdaniem "musi być jednym z", a komunikat zostaje."""
    faktura = _dodaj_fakture_offline(conn, numer="FV/2027/1", data_wystawienia="2027-03-10")
    uslugi_ksef.zadeklaruj_przypadek_offline(
        conn, kontekst=kontekst, faktura_id=faktura, offline_przypadek="komunikat", dzisiaj=date(2027, 3, 15)
    )

    wynik = uslugi_ksef.zadeklaruj_przypadek_offline(
        conn, kontekst=kontekst, faktura_id=faktura, offline_przypadek="offline24", dzisiaj=date(2027, 3, 15)
    )

    wiersz = _wiersz(conn, faktura)
    assert wiersz["offline_przypadek"] is None
    assert wiersz["offline_przypadek_zakonczono"] is None
    assert wynik.offline_przypadek is None
    assert wynik.termin_dosylki == date(2027, 3, 11)


def test_ponowna_awaria_bez_daty_zachowuje_zapisana_date(conn, kontekst):
    """Ponowna deklaracja tego samego przypadku bez daty nie kasuje daty zakończenia z komunikatu MF, więc termin
    liczy się z niej dalej. Ręcznie: awaria zakończona 12.03.2027 (piątek), data zostaje 12.03.2027. Przed poprawką
    druga deklaracja zeruje datę, a termin dosyłki znika."""
    faktura = _dodaj_fakture_offline(conn, numer="FV/2027/2", data_wystawienia="2027-03-10")
    uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura,
        offline_przypadek="awaria",
        zakonczono=date(2027, 3, 12),
        dzisiaj=date(2027, 3, 15),
    )

    wynik = uslugi_ksef.zadeklaruj_przypadek_offline(
        conn, kontekst=kontekst, faktura_id=faktura, offline_przypadek="awaria", dzisiaj=date(2027, 3, 15)
    )

    assert _wiersz(conn, faktura)["offline_przypadek_zakonczono"] == "2027-03-12"
    assert wynik.zakonczono == date(2027, 3, 12)
    assert wynik.termin_dosylki is not None


def test_niedostepnosc_bez_poczatku_odmawia_i_nie_zmienia_terminu(conn, kontekst):
    """R164#1. Faktura offline24 z 24.08.2026 (poniedziałek) dostaje 'niedostepnosc' z zakończeniem 27.08.
    Bez daty początku program nie wie, czy faktura powstała w okresie niedostępności (art. 106nh ust. 1),
    i odmawia. Liczby: termin offline24 = wtorek 25.08.2026, bez zmian po odmowie. Przed poprawką zapis
    przechodził i termin wychodził 28.08."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )
    with pytest.raises(KsefError, match="--poczatek") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            offline_przypadek="niedostepnosc",
            zakonczono=date(2026, 8, 27),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    wiersz = _wiersz(conn, faktura)
    assert wiersz["offline_przypadek"] is None
    assert wiersz["offline_przypadek_zakonczono"] is None
    assert uslugi_ksef.termin_dosylki_faktury(conn, faktura) == date(2026, 8, 25)


def test_niedostepnosc_zaczeta_po_wystawieniu_odmawia(conn, kontekst):
    """R164#1. Początek niedostępności 25.08.2026 jest po wystawieniu 24.08.2026: faktura nie powstała
    w okresie niedostępności, więc nie wolno jej przejść na 'niedostepnosc'. Art. 106nha przenosi
    tylko na awarię i komunikat. Liczby: termin offline24 pozostaje wtorek 25.08.2026."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )
    with pytest.raises(KsefError, match="okresie niedostępności") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            offline_przypadek="niedostepnosc",
            zakonczono=date(2026, 8, 27),
            poczatek=date(2026, 8, 25),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    assert _wiersz(conn, faktura)["offline_przypadek"] is None
    assert uslugi_ksef.termin_dosylki_faktury(conn, faktura) == date(2026, 8, 25)


def test_poczatek_niedostepnosci_tylko_przy_niedostepnosci(conn, kontekst):
    """R164#1. `--poczatek` z przypadkiem 'awaria' nie ma sensu (art. 106nh dotyczy niedostępności), więc
    odmowa, bez zapisu."""
    faktura = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )
    with pytest.raises(KsefError, match="wyłącznie") as odmowa:
        uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=kontekst,
            faktura_id=faktura,
            offline_przypadek="awaria",
            zakonczono=date(2026, 8, 27),
            poczatek=date(2026, 8, 24),
            dzisiaj=DZISIAJ,
        )
    assert odmowa.value.kod == "ksef.przypadek_offline"
    assert _wiersz(conn, faktura)["offline_przypadek"] is None
