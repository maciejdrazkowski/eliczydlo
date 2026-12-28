"""Zgłoszenie ZUS z umowy płacowej, od kartoteki do pliku KEDU 5.7.

Umowa z kartoteki płacowej daje osobę, kod tytułu i datę powstania obowiązku; plik przechodzi
`kedu_5_7.xsd` sprawdzony tu niezależnie od generatora. Termin 7 dni liczy się ręcznie z art. 36 ust. 4
ustawy o systemie ubezpieczeń społecznych; koniec przypadający na sobotę albo dzień wolny przechodzi na
następny dzień roboczy (art. 57 § 4 KPA przez art. 123 u.s.u.s.):

* umowa od 4.01.2027 (poniedziałek): 4.01 + 7 dni = 11.01.2027 (poniedziałek);
* umowa od 2.01.2027 (sobota): 2.01 + 7 dni = 9.01.2027, sobota, przesunięta na poniedziałek 11.01.2027.

Kod tytułu z umowy: 011000 (01 10 00, pracownik). Osoba: PESEL testowy 90010100009 (ur. 1.01.1990).
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW
from tests.conftest import oznacz_podmiot
from tests.dane_zgloszenia import DANE_OSOBY
from tests.test_zus_kedu_platnika import _cfg

PESEL_PRACOWNIK = "90010100009"
NS = {"k": PRZESTRZEN_NAZW}


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(cfg, conn, kontekst, obowiazuje_od: str) -> int:
    """Umowa o pracę Anny Testowej z kodem 011000, bez odmiennych pól (ta sama forma co w testach płac)."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst=obowiazuje_od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def _zxsd_ok(cfg, plik) -> None:
    """Walidacja niezależna od generatora: plik z dysku przeciw schematowi z konfiguracji."""
    from eliczydlo.core.xsd import WalidatorXSD

    wynik = WalidatorXSD(cfg.sciezka("xsd") / "kedu_5_7.xsd").waliduj(plik.read_bytes())
    assert wynik.ok, wynik.bledy


def _dane_osoby(cfg, conn, kontekst, pesel: str = PESEL_PRACOWNIK) -> None:
    """Dane osoby wpisane przez człowieka taką samą usługą co okno i strona."""
    uslugi_place.zapisz_dane_zgloszenia_osoby(cfg, conn, kontekst=kontekst, pesel_tekst=pesel, **DANE_OSOBY)


def test_zapis_bez_pol_zostawia_zapisane_dane_a_jawnie_pusty_lokal_czysci_tylko_lokal(tmp_path, conn, kontekst):
    # Zapis samego PESEL-u nie zmienia nic w kartotece; pusty `zameldowanie_lokal` czyści tylko ten jeden wpis.
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, "2027-01-04")
    _dane_osoby(cfg, conn, kontekst)
    przed = uslugi_place.dane_zgloszenia_osoby_stan(conn, pesel_tekst=PESEL_PRACOWNIK)
    uslugi_place.zapisz_dane_zgloszenia_osoby(cfg, conn, kontekst=kontekst, pesel_tekst=PESEL_PRACOWNIK)
    assert uslugi_place.dane_zgloszenia_osoby_stan(conn, pesel_tekst=PESEL_PRACOWNIK) == przed
    uslugi_place.zapisz_dane_zgloszenia_osoby(
        cfg, conn, kontekst=kontekst, pesel_tekst=PESEL_PRACOWNIK, zameldowanie_lokal=""
    )
    po = uslugi_place.dane_zgloszenia_osoby_stan(conn, pesel_tekst=PESEL_PRACOWNIK)
    assert po["zameldowanie_lokal"] == ""
    assert {k: v for k, v in po.items() if k != "zameldowanie_lokal"} == {
        k: v for k, v in przed.items() if k != "zameldowanie_lokal"
    }


def _zgloszenie_z_umowy(cfg, conn, kontekst, obowiazuje_od: str, dzis: date):
    umowa_id = _umowa(cfg, conn, kontekst, obowiazuje_od)
    _dane_osoby(cfg, conn, kontekst)
    wynik = uslugi_zus.zgloszenie_zus(
        cfg,
        conn, kontekst=kontekst,
        rodzaj="ZUA",
        umowa_id=umowa_id,
        kod_przyczyny="",
        dzis=dzis,
    )
    return umowa_id, wynik


def test_umowa_od_4_stycznia_daje_zua_z_terminem_11_stycznia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id, wynik = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-04", dzis=date(2027, 1, 4))

    assert wynik.rodzaj == "ZUA" and wynik.kod_tytulu == "011000"
    assert wynik.data == date(2027, 1, 4)
    assert wynik.termin == date(2027, 1, 11) and not wynik.po_terminie
    assert wynik.sciezka.name == f"ZUA-umowa-{umowa_id}-2027-01-04-011000.xml"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    # Pracownik: I p1 zaznaczone, data powstania w VI p1 i VII p1, chorobowe obowiązkowe (VI p4), I p3 pusta.
    assert root.findtext("k:ZUSZUA/k:I/k:p1", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:I/k:p3", NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p1", namespaces=NS) == "2027-01-04"
    assert root.findtext("k:ZUSZUA/k:VI/k:p4", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VII/k:p1", namespaces=NS) == "2027-01-04"
    assert root.find("k:ZUSZUA/k:VIII", NS) is None
    assert root.findtext("k:ZUSZUA/k:III/k:p6", namespaces=NS) == "ANNA"
    assert root.findtext("k:ZUSZUA/k:IV/k:p2", namespaces=NS) == "TESTOWA"
    assert root.findtext("k:ZUSZUA/k:IV/k:p3", namespaces=NS) == "POLSKIE"
    assert root.findtext("k:ZUSZUA/k:IV/k:p4", namespaces=NS) == "K"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0110"


def test_umowa_bez_nazwiska_rodowego_odmawia_z_nazwa_pola_i_bez_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
        )

    assert odmowa.value.kod == "zus.zgloszenie_brak_danych"
    assert "nazwisko rodowe" in str(odmowa.value)
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))


def test_umowa_od_2_stycznia_termin_przesuniety_z_soboty_na_poniedzialek(tmp_path, conn, kontekst):
    """Termin 2.01 + 7 dni = 9.01.2027 (sobota). Koniec terminu w sobotę przechodzi na dzień roboczy (art. 57 § 4 KPA,
    art. 123 u.s.u.s.), więc to poniedziałek 11.01.2027. Zapis na 9.01 zostałby w rejestrze jako termin minął."""
    cfg = _cfg(tmp_path)
    assert date(2027, 1, 2).weekday() == 5 and date(2027, 1, 9).weekday() == 5
    assert date(2027, 1, 11).weekday() == 0

    _umowa_id, wynik = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-02", dzis=date(2027, 1, 2))

    assert wynik.data == date(2027, 1, 2)
    assert wynik.termin == date(2027, 1, 11)
    assert not wynik.po_terminie
    _zxsd_ok(cfg, wynik.sciezka)


def test_umowa_po_terminie_jest_oznaczona(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    _umowa_id, wynik = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-04", dzis=date(2027, 1, 12))

    assert wynik.termin == date(2027, 1, 11) and wynik.po_terminie


def test_kod_i_data_podane_zastepuja_kartoteke_wlasciciela(tmp_path, conn, kontekst):
    """Właściciel ma w kartotece okres 05 10 od 14.07.2026, a zgłoszenie idzie z podanym kodem i datą:
    plik niesie to, co podano, i nie czyta okresu."""
    cfg = _cfg(tmp_path)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("zdrowotne",),
    )
    conn.commit()
    _dane_osoby(cfg, conn, kontekst, pesel="75031500005")

    wynik = uslugi_zus.zgloszenie_do_ubezpieczen(
        cfg, conn, rodzaj="ZUA", umowa_id=None, dzis=date(2027, 1, 4),
        kod_tytulu="011000", data=date(2027, 1, 4),
    )

    assert wynik.kod_tytulu == "011000" and wynik.data == date(2027, 1, 4)
    assert wynik.termin == date(2027, 1, 11)
    assert wynik.sciezka.name == "ZUA-wlasciciel-2027-01-04-011000.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def test_wlasciciel_z_dobrowolnym_chorobowym_niesie_wniosek_w_viii(tmp_path, conn, kontekst):
    """Właściciel JDG z chorobowym w zakresie okresu: VIII p5 zaznaczone, a p6 to dzień powstania obowiązku
    14.07, choć plik powstaje 20.07: termin mija 21.07, więc zgłoszenie jest w terminie (art. 14 ust. 1a u.s.u.s.).
    Chorobowe właściciela nie jest obowiązkowe, więc VI p4 jest pusta."""
    cfg = _cfg(tmp_path)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne"),
    )
    conn.commit()
    _dane_osoby(cfg, conn, kontekst, pesel="75031500005")

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
    )

    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:VI/k:p1", namespaces=NS) == "2026-07-14"
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:VI/k:p4", NS) is None
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2026-07-14"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0510"


def test_podany_tytul_nie_wymaga_okresu_w_kartotece(tmp_path, conn, kontekst):
    """Bez okresu właściciel odmawia, gdy tytułu nie podano. Z kodem i datą zgłoszenie powstaje."""
    cfg = _cfg(tmp_path)
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    conn.commit()
    _dane_osoby(cfg, conn, kontekst, pesel="75031500005")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_do_ubezpieczen(cfg, conn, rodzaj="ZUA", umowa_id=None, dzis=date(2027, 1, 4))
    assert odmowa.value.kod == "zus.zgloszenie_brak_tytulu"

    wynik = uslugi_zus.zgloszenie_do_ubezpieczen(
        cfg, conn, rodzaj="ZUA", umowa_id=None, dzis=date(2027, 1, 4),
        kod_tytulu="011000", data=date(2027, 1, 4),
    )
    _zxsd_ok(cfg, wynik.sciezka)


@pytest.mark.parametrize(
    ("kod_tytulu", "data"),
    [("011000", None), (None, date(2027, 1, 4))],
)
def test_kod_albo_data_bez_drugiego_odmawia(tmp_path, conn, kod_tytulu, data):
    cfg = _cfg(tmp_path)

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_do_ubezpieczen(
            cfg, conn, rodzaj="ZUA", umowa_id=None, dzis=date(2027, 1, 4), kod_tytulu=kod_tytulu, data=data
        )

    assert odmowa.value.kod == "zus.zgloszenie_dane"
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))


def test_zwua_z_podanym_kodem_i_ostatnim_dniem_bez_kartoteki(tmp_path, conn):
    """Ostatni dzień tytułu 31.12.2026 (podany): wyrejestrowanie z 1.01.2027, termin 7.01.2027 (art. 36 ust. 11)."""
    cfg = _cfg(tmp_path)
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    conn.commit()

    wynik = uslugi_zus.wyrejestrowanie_zwua(
        cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1),
        kod_tytulu="051000", data=date(2026, 12, 31),
    )

    assert wynik.data == date(2027, 1, 1)
    assert wynik.termin == date(2027, 1, 7)
    assert wynik.sciezka.name == "ZWUA-wlasciciel-2027-01-01-051000.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def _wlasciciel_z_tytulem_zakonczonym_i_nowym(conn):
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE rola = 'wlasciciel'").fetchone()[0]
    for kod, od, do in (("05 10 00", date(2026, 1, 1), date(2026, 12, 31)), ("05 70 00", date(2027, 1, 1), None)):
        podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu=kod, obowiazuje_od=od, obowiazuje_do=do,
            podstawa_zdrowotnej="dochod", zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
            podstawa_deklarowana="5652.00",
        )
    conn.commit()


def test_zwua_wlasciciela_bez_tytulu_idzie_za_zakonczony_okres(tmp_path, conn):
    """Zmiana tytułu 05 10 na 05 70 od 1.01.2027: ZWUA dotyczy zakończonego 05 10 (ostatni dzień 31.12.2026), a nie
    otwartego 05 70. Ręcznie: wyrejestrowanie od 1.01.2027, termin 7.01.2027 (art. 36 ust. 11 u.s.u.s.)."""
    cfg = _cfg(tmp_path)
    _wlasciciel_z_tytulem_zakonczonym_i_nowym(conn)

    wynik = uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1))

    assert wynik.kod_tytulu.replace(" ", "") == "051000"
    assert wynik.data == date(2027, 1, 1)
    assert wynik.termin == date(2027, 1, 7)
    assert wynik.sciezka.name == "ZWUA-wlasciciel-2027-01-01-051000.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def _zlecenie_w_zbiegu(cfg, conn, kontekst) -> int:
    """Zlecenie w zbiegu z etatem: zakres to sama zdrowotna (`zakres_skladek_dla`), więc zgłasza się ZZA, nie ZUA."""
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst, imie="Anna", nazwisko="Testowa", pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2027-01-04", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, wymiar_etatu=None,
        oswiadczenie="zbieg_z_etatem", oswiadczenie_data_tekst="2027-01-04",
    )
    _dane_osoby(cfg, conn, kontekst)
    return umowa_id


def test_zwua_nie_wyrejestrowuje_przedluzonego_tytulu(tmp_path, conn):
    """Zmiana podstawy: 05 10 do 31.03.2026 i 05 10 od 1.04.2026 (otwarty). To jeden tytuł, więc ZWUA nie ma:
    zakończony okres jest przedłużony następnym z tym samym kodem i zakresem. Bez poprawki ZWUA szedło z 31.03.2026."""
    cfg = _cfg(tmp_path)
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE rola = 'wlasciciel'").fetchone()[0]
    for od, do in ((date(2026, 1, 1), date(2026, 3, 31)), (date(2026, 4, 1), None)):
        podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu="05 10 00", obowiazuje_od=od, obowiazuje_do=do,
            podstawa_zdrowotnej="dochod", zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe", "zdrowotne"),
            podstawa_deklarowana=None,
        )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2026, 6, 1))
    assert blad.value.kod == "zus.zgloszenie_tytul_trwa"
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_odrzucone_zgloszenie_nie_blokuje_poprawionego_pliku(tmp_path, conn, kontekst):
    """ZUA odnotowane i odrzucone przez ZUS (status `odrzucone`). Poprawiona ulica zameldowania zmienia bajty pliku o tej
    samej nazwie (rodzaj, klucz, data). Blokada nadpisania liczyła też odrzucone wpisy, więc zapis odmawia
    `zus.zgloszenie_zlozone`, a rejestr nie pozwala usunąć wpisu. Bez poprawki ten test jest czerwony."""
    cfg = _cfg(tmp_path)
    umowa_id, pierwszy = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-04", dzis=date(2027, 1, 4))
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal="inny",
        rodzaj="ZUA",
        zlozono="2027-01-05 10:00",
        status="odrzucone",
        plik_zlozony=pierwszy.sciezka,
    )
    conn.commit()
    uslugi_place.zapisz_dane_zgloszenia_osoby(
        cfg, conn, kontekst=kontekst, pesel_tekst=PESEL_PRACOWNIK, **{**DANE_OSOBY, "zameldowanie_ulica": "Inna"}
    )

    poprawiony = uslugi_zus.zgloszenie_zus(
        cfg,
        conn, kontekst=kontekst,
        rodzaj="ZUA",
        umowa_id=umowa_id,
        kod_przyczyny="",
        dzis=date(2027, 1, 4),
    )

    assert poprawiony.sha256 != pierwszy.sha256
    assert poprawiony.sciezka.read_bytes() == poprawiony.xml
    _zxsd_ok(cfg, poprawiony.sciezka)


def _dwa_zakonczone_tytuly_wlasciciela(conn) -> tuple[int, int]:
    """Dwa zakończone tytuły właściciela: 05 10 00 od 1.01.2026 do 31.12.2026 (starszy) i 05 70 00 od 1.01.2027 do
    30.06.2027 (nowszy). Zwraca numery okresów w kolejności (starszy, nowszy)."""
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="75031500005", rola="wlasciciel"
    )
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE rola = 'wlasciciel'").fetchone()[0]
    for kod, od, do in (
        ("05 10 00", date(2026, 1, 1), date(2026, 12, 31)),
        ("05 70 00", date(2027, 1, 1), date(2027, 6, 30)),
    ):
        podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu=kod, obowiazuje_od=od, obowiazuje_do=do,
            podstawa_zdrowotnej="dochod", zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
            podstawa_deklarowana="5652.00",
        )
    conn.commit()
    okresy = podatki_ubezpieczenie.okresy_osoby(conn, uid)
    return okresy[1].id, okresy[0].id


def test_zwua_nowszy_zlozony_odmowa_wymienia_starszy_tytul(tmp_path, conn, kontekst):
    """Najnowszy zakończony tytuł (05 70 do 30.06.2027) ma już złożone ZWUA. Odmowa wymienia starszy zakończony tytuł
    bez złożonego ZWUA: kod 05 10 00, ostatni dzień 31.12.2026 i numer okresu, oraz mówi, jak go wskazać."""
    cfg = _cfg(tmp_path, forma="jdg")
    starszy, _nowszy = _dwa_zakonczone_tytuly_wlasciciela(conn)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZWUA", zlozono="2027-07-05",
        identyfikator="wlasciciel-2027-07-01-057000",
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 10))

    assert blad.value.kod == "zus.zgloszenie_zlozone"
    komunikat = str(blad.value)
    assert f"okres {starszy}: kod 05 10 00, ostatni dzień 2026-12-31" in komunikat
    assert "zus wyrejestrowanie --przyczyna KOD --okres ID" in komunikat
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_zwua_wskazany_starszy_okres_buduje_plik_z_jego_kodem_i_data(tmp_path, conn, kontekst):
    """Ten sam stan co wyżej, ale okres wskazany numerem: plik ZWUA z kodem 051000 i dniem wyrejestrowania 1.01.2027.
    Ręcznie: ostatni dzień 31.12.2026, wyrejestrowanie 1.01.2027, termin 7.01.2027 (art. 36 ust. 11 u.s.u.s.)."""
    cfg = _cfg(tmp_path, forma="jdg")
    starszy, _nowszy = _dwa_zakonczone_tytuly_wlasciciela(conn)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZWUA", zlozono="2027-07-05",
        identyfikator="wlasciciel-2027-07-01-057000",
    )
    conn.commit()

    wynik = uslugi_zus.wyrejestrowanie_zwua(
        cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 10), okres_id=starszy,
    )

    assert wynik.kod_tytulu.replace(" ", "") == "051000"
    assert wynik.data == date(2027, 1, 1)
    assert wynik.termin == date(2027, 1, 7)
    assert wynik.sciezka.name == "ZWUA-wlasciciel-2027-01-01-051000.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def test_zwua_wskazany_okres_ze_zlozonym_zwua_odmawia(tmp_path, conn, kontekst):
    """Wskazany numer okresu, którego ZWUA jest już złożone, dostaje odmowę tym samym kodem co sprawdzenie domyślne."""
    cfg = _cfg(tmp_path, forma="jdg")
    _starszy, nowszy = _dwa_zakonczone_tytuly_wlasciciela(conn)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZWUA", zlozono="2027-07-05",
        identyfikator="wlasciciel-2027-07-01-057000",
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.wyrejestrowanie_zwua(
            cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 10), okres_id=nowszy,
        )
    assert blad.value.kod == "zus.zgloszenie_zlozone"
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_zwua_okres_spoza_kartoteki_wlasciciela_odmawia(tmp_path, conn):
    cfg = _cfg(tmp_path, forma="jdg")
    _dwa_zakonczone_tytuly_wlasciciela(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.wyrejestrowanie_zwua(
            cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 10), okres_id=999999,
        )
    assert blad.value.kod == "zus.zgloszenie_okres_obcy"


def _zaleglosc_zua_umowy(cfg, conn, umowa_id: int, dzisiaj: date) -> list:
    return [
        p
        for p in uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj).pozycje
        if p.obowiazek == f"ZUS ZUA, umowa nr {umowa_id}"
    ]


def test_dwa_okresy_wlasciciela_zwua_zdejmuje_tylko_swoj(tmp_path, conn, kontekst):
    """Właściciel ma dwa okresy: 05 10 od 1.01.2026 do 31.12.2026 i 05 70 od 1.01.2027, a działalność kończy się 30.09.2027
    (`data_zakonczenia` z configu). ZWUA za pierwszy okres, odnotowany poza programem z identyfikatorem
    `wlasciciel-2027-01-01-051000`, nie zdejmuje ZWUA za drugi: jego identyfikator to `wlasciciel-2027-10-01-057000`.
    Ręcznie: wyrejestrowanie z 1.10.2027, termin 30.09 + 7 dni = 7.10.2027 (art. 36 ust. 11 u.s.u.s.)."""
    cfg = _cfg(tmp_path, forma="jdg")
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2027, 9, 30)
    _wlasciciel_z_tytulem_zakonczonym_i_nowym(conn)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZWUA", zlozono="2027-01-07",
        identyfikator="wlasciciel-2027-01-01-051000",
    )

    assert uslugi_zus.zgloszenie_zlozone(cfg, conn, rodzaj="ZWUA", identyfikator="wlasciciel-2027-01-01-051000")
    assert not uslugi_zus.zgloszenie_zlozone(cfg, conn, rodzaj="ZWUA", identyfikator="wlasciciel-2027-10-01-057000")

    wynik = uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 10, 1))

    assert wynik.data == date(2027, 10, 1)
    assert wynik.termin == date(2027, 10, 7)
    assert wynik.sciezka.name == "ZWUA-wlasciciel-2027-10-01-057000.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def test_zua_zlozone_z_pliku_bez_kodu_w_nazwie_nie_wraca_jako_zalegle(tmp_path, conn, kontekst):
    """Wydane wersje zapisywały `ZUA-umowa-<id>-2027-01-04.xml`, bez kodu tytułu, a dziennik niósł nazwę, kod i skrót.
    Złożenie odnotowane tym plikiem dalej zdejmuje ZUA umowy 011000 z 4.01.2027, a nie zdejmuje 041100 z tej samej daty."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    assert len(_zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 1, 20))) == 1
    stary = tmp_path / f"ZUA-umowa-{umowa_id}-2027-01-04.xml"
    stary.write_bytes(b"<KEDU>zgloszenie z wydanej wersji</KEDU>")
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="zgloszenie_zus_zapisane",
            encja="zgloszenie_zus",
            dane_po={
                "rodzaj": "ZUA",
                "plik": stary.name,
                "sha256": hashlib.sha256(stary.read_bytes()).hexdigest(),
                "kod_tytulu": "011000",
                "data": "2027-01-04",
                "termin": "2027-01-11",
            },
        )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-10", plik_zlozony=stary,
    )

    assert _zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 1, 20)) == []
    assert not uslugi_zus.zgloszenie_zlozone(
        cfg, conn, rodzaj="ZUA", identyfikator=f"umowa-{umowa_id}-2027-01-04-041100"
    )


def test_korekta_daty_umowy_otwiera_zua_na_nowo(tmp_path, conn, kontekst):
    """Umowa od 4.01.2027 odnotowana z identyfikatorem `umowa-<id>-2027-01-04-011000` nie ma zaległości. Korekta
    daty na 1.02.2027 daje inny identyfikator, więc ZUA wraca na listę: 1.02 + 7 dni = 8.02.2027 (poniedziałek),
    a dziś 10.02.2027 jest po terminie."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-10",
        identyfikator=f"umowa-{umowa_id}-2027-01-04-011000",
    )
    assert _zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 2, 10)) == []

    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2027-02-01", obowiazuje_do_tekst=None, wynagradzany=True, kod_tytulu="011000",
        kup="podstawowe", pit2=False, ppk="nie_uczestniczy", dobrowolne_chorobowe=False, wymiar_etatu="1/1",
        pit2_platnikow=1, wniosek_31c=False,
    )

    assert [p.termin for p in _zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 2, 10))] == [date(2027, 2, 8)]


def test_zmiana_kodu_0110_na_0411_otwiera_zua_na_nowo(tmp_path, conn, kontekst):
    """Pracownik (0110) od 4.01.2027 odnotowany z identyfikatorem `umowa-<id>-2027-01-04-011000`. Umowa zlecenia (0411)
    od tej samej daty to inny kod przy tej samej dacie, więc to nowe zgłoszenie: `umowa-<id>-2027-01-04-041100`
    nie jest odnotowany. Ręcznie: termin 4.01 + 7 dni = 11.01.2027, a dziś 20.01.2027 jest po terminie."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-10",
        identyfikator=f"umowa-{umowa_id}-2027-01-04-011000",
    )
    assert _zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 1, 20)) == []

    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2027-01-04", obowiazuje_do_tekst=None, wynagradzany=True, kod_tytulu="041100",
        kup="procent20", pit2=False, ppk="nie_uczestniczy", dobrowolne_chorobowe=False,
        pit2_platnikow=1, wniosek_31c=False,
    )

    assert [p.termin for p in _zaleglosc_zua_umowy(cfg, conn, umowa_id, date(2027, 1, 20))] == [date(2027, 1, 11)]


def test_instrukcja_dla_pliku_z_programu_niesie_identyfikator_i_plik(tmp_path, conn, kontekst):
    """Plik z programu odnotowany samym identyfikatorem nie jest chroniony przed nadpisaniem: ochroną jest skrót pliku
    zapisany w rejestrze (`_zapisz_zgloszenie`). Instrukcja po zapisie i instrukcja terminu mają więc `--identyfikator`
    razem z `--plik-zlozony`; sam identyfikator zostaje dla zgłoszenia złożonego poza programem."""
    cfg = _cfg(tmp_path)
    umowa_id, wynik = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-04", dzis=date(2027, 1, 4))
    ident = f"umowa-{umowa_id}-2027-01-04-011000"

    assert wynik.identyfikator == ident
    assert f"--identyfikator {ident} --zlozono <data> --plik-zlozony {wynik.sciezka}" in uslugi_zus.opis_zgloszenia(wynik)

    opisy = [o for _data, o in uslugi_zus.terminy_zgloszen_zus(cfg, conn) if f"umowa nr {umowa_id} " in o]
    assert len(opisy) == 1
    assert f"--identyfikator {ident} --plik-zlozony <ścieżka z dane/eksport/> --zlozono <data>" in opisy[0]


def _zlecenie_z_chorobowym(cfg, conn, kontekst, od: str = "2027-01-04") -> int:
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst, imie="Anna", nazwisko="Testowa", pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst=od, obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=True, wymiar_etatu=None,
    )
    _dane_osoby(cfg, conn, kontekst)
    return umowa_id


def test_zlecenie_z_chorobowym_niesie_wniosek_w_viii_w_terminie(tmp_path, conn, kontekst):
    """Zleceniobiorca z dobrowolnym chorobowym: ZUA powstaje, VIII p5 zaznaczone, p6 to dzień od którego ma
    obowiązywać. Zgłoszone w terminie (4.01 + 7 dni = 11.01), więc p6 to data powstania obowiązku (art. 14 ust. 1a).
    VI p4 jest pusta, bo chorobowe zlecenia nie jest obowiązkowe."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_chorobowym(cfg, conn, kontekst)
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
    )
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:VI/k:p4", NS) is None
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2027-01-04"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0411"


def test_zlecenie_z_chorobowym_po_terminie_liczy_od_dnia_zlozenia(tmp_path, conn, kontekst):
    """Zgloszenie po terminie (11.01, dziś 20.01): chorobowe nie idzie od daty powstania, tylko nie wcześniej niż od
    dnia złożenia (art. 14 ust. 1 i 1a). Plik idzie z datą złożenia = dziś, oznaczony jako po terminie."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_chorobowym(cfg, conn, kontekst)
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 20), kontekst=kontekst,
    )
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2027-01-20"
    assert wynik.po_terminie


def test_zlecenie_w_zbiegu_daje_zza_bez_wniosku(tmp_path, conn, kontekst):
    """Zleceniobiorca w zbiegu z etatem ma tylko zdrowotną, więc zgłasza się ZZA. ZZA nie niesie wniosku o chorobowe:
    I p1 zaznaczone i przechodzi XSD.
    Blok VIII to w ZZA adres zameldowania (w ZUA wniosek), a ZZA nie ma pola na datę wniosku."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_w_zbiegu(cfg, conn, kontekst)
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZZA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
    )
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZZA/k:I/k:p1", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZZA/k:VI/k:p1", namespaces=NS) == "2027-01-04"
    assert root.findtext("k:ZUSZZA/k:VIII/k:p1", namespaces=NS) == "00001"


def test_status_osoby_z_karty_idzie_do_kodu_tytulu(tmp_path, conn, kontekst):
    """Prawo do emerytury lub renty (1) i stopień niepełnosprawności (2) z karty osoby to 5. i 6. cyfra kodu tytułu
    (V p1 p2 i p3). Kod z umowy niesie 00, więc bez wpisu na karcie zera zostają (zob. `kod_tytulu_dla_osoby`)."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    _dane_osoby(cfg, conn, kontekst)
    uid = place_kartoteka.pobierz_umowe(conn, umowa_id).ubezpieczony_id
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="1", stopien="2", od_dnia=date(2026, 1, 1))
    conn.commit()

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
    )

    assert wynik.kod_tytulu == "011012"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0110"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p2", namespaces=NS) == "1"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p3", namespaces=NS) == "2"


def test_dane_osoby_odmawiaja_pustej_i_za_dlugiej_wartosci_bez_zapisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, "2027-01-04")

    for nazwisko, obywatelstwo in (("  ", "polskie"), ("N" * 32, "polskie"), ("Nowak", "O" * 23)):
        with pytest.raises(NieprawidloweDaneError) as odmowa:
            uslugi_place.zapisz_dane_zgloszenia_osoby(
                cfg, conn, kontekst=kontekst, pesel_tekst=PESEL_PRACOWNIK,
                **{**DANE_OSOBY, "nazwisko_rodowe": nazwisko, "obywatelstwo": obywatelstwo},
            )
        assert odmowa.value.kod == "place.dane_osoby"

    assert conn.execute("SELECT COUNT(*) FROM ubezpieczony WHERE nazwisko_rodowe IS NOT NULL").fetchone()[0] == 0


@pytest.mark.parametrize(
    "zmiana",
    [
        {"kod_zawodu": ""},
        {"kod_zawodu": "21430"},
        {"kod_zawodu": "21430A"},
        {"kod_oddzialu_nfz": "1010"},
        {"kod_oddzialu_nfz": "101"},
        {"kod_oddzialu_nfz": "17R"},
        {"kod_oddzialu_nfz": "7R"},
        {"zameldowanie_kod": "0001"},
        {"zameldowanie_dom": ""},
        {"zamieszkanie_miejscowosc": "Inne"},
    ],
)
def test_dane_osoby_odmawiaja_zlego_formatu_i_brakow_bez_zapisu(tmp_path, conn, kontekst, zmiana):
    """Kod zawodu 6 cyfr, kod NFZ 01R–16R, kod pocztowy 5 cyfr, wymagane pola adresu. Adres zamieszkania
    podany tylko po części to brak, nie adres: odmowa bez zapisu."""
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, "2027-01-04")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_place.zapisz_dane_zgloszenia_osoby(
            cfg, conn, kontekst=kontekst, pesel_tekst=PESEL_PRACOWNIK, **{**DANE_OSOBY, **zmiana},
        )
    assert odmowa.value.kod == "place.dane_osoby"
    assert conn.execute("SELECT COUNT(*) FROM ubezpieczony WHERE kod_zawodu IS NOT NULL").fetchone()[0] == 0


def test_zua_pracownika_niesie_kod_zawodu_nfz_i_adres_zameldowania(tmp_path, conn, kontekst):
    """Kod zawodu w X p1, kod NFZ w VII p2, adres zameldowania w XI. Kod pocztowy 00-001 idzie do pliku jako 00001.
    Zamieszkania i korespondencji, których nie ma w karcie, bloku XII i XIII plik nie niesie."""
    cfg = _cfg(tmp_path)
    _, wynik = _zgloszenie_z_umowy(cfg, conn, kontekst, "2027-01-04", dzis=date(2027, 1, 4))
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:X/k:p1", namespaces=NS) == "214301"
    assert root.findtext("k:ZUSZUA/k:VII/k:p2", namespaces=NS) == "07R"
    assert root.findtext("k:ZUSZUA/k:XI/k:p1", namespaces=NS) == "00001"
    assert root.findtext("k:ZUSZUA/k:XI/k:p2", namespaces=NS) == "Testowo"
    assert root.findtext("k:ZUSZUA/k:XI/k:p3", namespaces=NS) == "Gmina Testowa"
    assert root.findtext("k:ZUSZUA/k:XI/k:p4", namespaces=NS) == "Testowa"
    assert root.findtext("k:ZUSZUA/k:XI/k:p5", namespaces=NS) == "1"
    assert root.find("k:ZUSZUA/k:XII", namespaces=NS) is None
    assert root.find("k:ZUSZUA/k:XIII", namespaces=NS) is None


def test_zza_niesie_kod_zawodu_nfz_i_adres_zameldowania_w_blokach_zza(tmp_path, conn, kontekst):
    """ZZA: kod zawodu w V p2, kod NFZ w VI p2, adres zameldowania w VIII. Bez zamieszkania i korespondencji
    bloki IX i X nie wystepują."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_w_zbiegu(cfg, conn, kontekst)
    wynik = uslugi_zus.zgloszenie_do_ubezpieczen(cfg, conn, rodzaj="ZZA", umowa_id=umowa_id, dzis=date(2027, 1, 4))
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZZA/k:V/k:p2", namespaces=NS) == "214301"
    assert root.findtext("k:ZUSZZA/k:VI/k:p2", namespaces=NS) == "07R"
    assert root.findtext("k:ZUSZZA/k:VIII/k:p1", namespaces=NS) == "00001"
    assert root.find("k:ZUSZZA/k:IX", namespaces=NS) is None
    assert root.find("k:ZUSZZA/k:X", namespaces=NS) is None


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_zpa_odmawia_w_kazdej_formie_przed_plikiem_i_wpisem(tmp_path, conn, kontekst, forma):
    """Spółka z KRS nie składa ZPA do ZUS (art. 43 ust. 5c u.s.u.s.): usługa odmawia w każdej formie, zanim powstanie
    plik i wpis, i wskazuje NIP-8. Przed poprawką spółka z KRS dostała plik ZPA."""
    cfg = _cfg(tmp_path, forma=forma)

    with pytest.raises(NieprawidloweDaneError, match="NIP-8") as blad:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="ZPA", umowa_id=None, kod_przyczyny="", dzis=date(2027, 1, 4),
        )

    assert blad.value.kod == "zus.zgloszenie_zpa_krs"
    assert not any(cfg.sciezka("eksport").glob("ZPA-*"))
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zgloszenie_zus_zapisane'"
    ).fetchone()[0] == 0


def test_zgloszenie_zus_odmawia_rodzaju_spoza_listy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")

    with pytest.raises(NieprawidloweDaneError, match="nie jest ani ZUA, ZZA, ani ZWUA") as blad:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="RUD", umowa_id=None, kod_przyczyny="", dzis=date(2027, 1, 4),
        )

    assert blad.value.kod == "zus.zgloszenie_dane"
    assert not any(cfg.sciezka("eksport").glob("RUD-*"))


def test_zua_zlecenia_w_zbiegu_odmawia_wskazaniem_zza(tmp_path, conn, kontekst):
    """Zlecenie w zbiegu niesie tylko składkę zdrowotną: ZUA to błąd rodzaju. Plik i wpis w dzienniku nie powstają."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_w_zbiegu(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="Złóż ZZA") as blad:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
        )

    assert blad.value.kod == "zus.zgloszenie_dane"
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))


def test_zza_umowy_o_prace_odmawia_wskazaniem_zua(tmp_path, conn, kontekst):
    """Pracownik z pełnymi składkami (umowa o pracę, kod 011000) zgłasza się ZUA, nie ZZA."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    _dane_osoby(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="Złóż ZUA") as blad:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZZA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
        )

    assert blad.value.kod == "zus.zgloszenie_dane"
    assert not any(cfg.sciezka("eksport").glob("ZZA-*"))


def test_zlecenie_z_chorobowym_od_17_grudnia_termin_przesuniety_za_swieta(tmp_path, conn, kontekst):
    """Zleceniobiorca z dobrowolnym chorobowym od 17.12.2026. Siódmy dzień to 24.12 (czwartek, Wigilia wolna od 2025 r.),
    potem 25.12 (piątek, święto), 26.12 (sobota i święto), 27.12 (niedziela): termin to poniedziałek 28.12.2026.
    ZUA z 28.12 jest w terminie, więc VIII p6 to dzień powstania obowiązku 17.12, a nie dzień złożenia (art. 14 ust. 1a).
    Przed poprawką termin wypadał 24.12, zgłoszenie 28.12 uchodziło za spóźnione, a p6 dostawało 28.12."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_chorobowym(cfg, conn, kontekst, od="2026-12-17")
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2026, 12, 28), kontekst=kontekst,
    )

    assert wynik.termin == date(2026, 12, 28) and not wynik.po_terminie
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2026-12-17"


def test_zwua_po_zmianie_statusu_w_umowie_niesie_emeryture_a_zua_nie(tmp_path, conn, kontekst):
    """Zlecenie od 1.01.2026 do 30.06.2027, a od 1.01.2027 prawo do emerytury. ZUA z początku tytułu niesie kod bez
    emerytury (041100), a ZWUA z ostatniego dnia tytułu kod z emeryturą (041110): piąta cyfra to prawo do emerytury
    obowiązujące w miesiącu, którego dotyczy pozycja (`kod_tytulu_dla_osoby`). Dwa różne miesiące, dwa różne kody."""
    cfg = _cfg(tmp_path)
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst, imie="Anna", nazwisko="Testowa", pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2027-06-30",
        wynagradzany=True, kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=True, wymiar_etatu=None,
    )
    _dane_osoby(cfg, conn, kontekst)
    uid = place_kartoteka.pobierz_umowe(conn, umowa_id).ubezpieczony_id
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="1", stopien="0", od_dnia=date(2027, 1, 1))
    conn.commit()

    zua = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2026, 1, 5), kontekst=kontekst,
    )
    zwua = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZWUA", umowa_id=umowa_id, kod_przyczyny="100", dzis=date(2027, 7, 7), kontekst=kontekst,
    )

    assert zua.kod_tytulu == "041100"
    assert zwua.kod_tytulu == "041110"
    assert zwua.data == date(2027, 7, 1)
    _zxsd_ok(cfg, zua.sciezka)
    _zxsd_ok(cfg, zwua.sciezka)
    zua_xml = etree.fromstring(zua.sciezka.read_bytes())
    assert zua_xml.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0411"
    assert zua_xml.findtext("k:ZUSZUA/k:V/k:p1/k:p2", namespaces=NS) == "0"
    zwua_xml = etree.fromstring(zwua.sciezka.read_bytes())
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p1", namespaces=NS) == "0411"
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p2", namespaces=NS) == "1"
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p3", namespaces=NS) == "0"


# --- Wspólnik jednoosobowej spółki z o.o. (05 43 00): ZUA przy tytule wspólnika, ZZA przy tytule jdg ---
#
# Ręcznie: okres wspólnika od 1.09.2026 (wtorek). Termin 7 dni to 8.09.2026 (wtorek, dzień roboczy). Plik z 3.09.2026
# jest w terminie, więc wniosek o chorobowe (VIII p6) to 1.09.2026, czyli dzień powstania obowiązku (art. 14 ust. 1a).

PESEL_WLASCICIELA = "75031500005"


def _wspolnik_z_wlascicielem(
    cfg, conn, kontekst, *, tytul: str | None, chorobowa: bool | None, etat: str | None = None,
    jdg_do: date | None = None,
) -> None:
    """Właściciel z okresem JDG 05 10 00 od 14.07.2026 (`jdg_do` to koniec JDG, bez niego trwa). Bez okresu JDG
    `zapisz_okres` wspólnika odmawia (`_ma_jdg`), więc zgłoszenie nie dochodzi do testowanego kodu."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA, rola="wlasciciel"
    )
    assert uid is not None
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=jdg_do,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("zdrowotne",),
    )
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek=tytul
    )
    if chorobowa is not None:
        podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=chorobowa)
    if etat is not None:
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=uid, miesiac_od="2026-09", miesiac_do=None, kwota=Decimal(etat)
        )
    conn.commit()


def test_wspolnik_zua_z_chorobowa_niesie_wniosek_w_viii(tmp_path, conn, kontekst):
    """Odpowiedź „chorobowa tak” w okresie wspólnika idzie do ZUA jako wniosek o dobrowolne chorobowe. Bez poprawki
    ZUA nie miało bloku VIII, a DRA liczyło składkę chorobową, której ZUS nie objął."""
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="wspolnik", chorobowa=True)

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))

    assert wynik.rodzaj == "ZUA" and wynik.kod_tytulu == "054300"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.xml)
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2026-09-01"
    # Chorobowe dobrowolne nie jest obowiązkowe, więc VI p4 pusta; emerytalne i rentowe są obowiązkowe.
    assert root.findtext("k:ZUSZUA/k:VI/k:p4", namespaces=NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"


def test_wspolnik_zua_bez_chorobowa_nie_niesie_wniosku_w_viii(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="wspolnik", chorobowa=False)

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))

    root = etree.fromstring(wynik.xml)
    assert root.find("k:ZUSZUA/k:VIII", namespaces=NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"


def test_wspolnik_zua_bez_odpowiedzi_o_chorobowa_odmawia(tmp_path, conn, kontekst):
    """Brak odpowiedzi o chorobową to odmowa tym samym kodem co składka DRA: program nie zgaduje, czy wniosek był."""
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="wspolnik", chorobowa=None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))
    assert blad.value.kod == podatki_wspolnik.KOD_CHOROBOWA_NIEUSTALONA
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))


def test_wspolnik_z_tytulem_jdg_zgloszenie_to_zza(tmp_path, conn, kontekst):
    """Tytuł jdg: składki społeczne płaci JDG, więc wspólnik zgłasza się tylko do zdrowotnego. Bez poprawki ZZA
    było odmawiane, a ZUA szło z pustym blokiem VI."""
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="jdg", chorobowa=None)

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZZA", kod_przyczyny="", dzis=date(2026, 9, 3))

    assert wynik.rodzaj == "ZZA" and wynik.kod_tytulu == "054300"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.xml)
    assert root.findtext("k:ZUSZZA/k:VI/k:p1", namespaces=NS) == "2026-09-01"
    assert root.find("k:ZUSZUA", namespaces=NS) is None


def test_wspolnik_z_tytulem_jdg_zua_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="jdg", chorobowa=None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))
    assert blad.value.kod == "zus.zgloszenie_dane"
    assert "ZZA" in str(blad.value)
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))


@pytest.mark.parametrize("tytul", ["jdg", "wspolnik"])
def test_wspolnik_z_etatem_od_minimalnej_zua_odmawia_a_zza_idzie(tmp_path, conn, kontekst, tytul):
    """Etat 5 000,00 zł ponad minimalne 4 806,00 zł: składki społeczne wspólnika są dobrowolne (art. 9 ust. 1 u.s.u.s.),
    więc ZUA odmawia ze wskazówką na ZZA i nie zapisuje pliku. ZZA (sama zdrowotna) powstaje przy każdym tytule.
    Przed poprawką ZZA przy tytule `wspolnik` odmawiało, a ZUA odmawiało też, więc przy tym tytule nie było żadnej
    drogi zgłoszenia."""
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul=tytul, chorobowa=None, etat="5000.00")

    with pytest.raises(NieprawidloweDaneError) as zua:
        uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))
    assert zua.value.kod == podatki_wspolnik.KOD_WSPOLNIK_DOBROWOLNY
    assert "ZZA" in str(zua.value)
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_zgloszenie").fetchone()[0] == 0

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZZA", kod_przyczyny="", dzis=date(2026, 9, 3))
    assert wynik.rodzaj == "ZZA" and wynik.kod_tytulu == "054300"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.xml)
    assert root.findtext("k:ZUSZZA/k:VI/k:p1", namespaces=NS) == "2026-09-01"
    assert root.find("k:ZUSZUA", namespaces=NS) is None
    assert [tuple(w) for w in conn.execute("SELECT rodzaj FROM wspolnik_zgloszenie")] == [("ZZA",)]


def test_po_zakonczeniu_jdg_zua_bez_wyboru_tytulu_nie_odmawia(tmp_path, conn, kontekst):
    """JDG zakończona 31.08.2026, wpis wspólnika 1.09.2026 bez wybranego tytułu. Po zakończeniu JDG tytuł nie
    rozstrzyga (`po_zakonczeniu`), a składki społeczne są obowiązkowe (brak etatu), więc ZUA idzie bez wyboru.
    Przed poprawką odmowa `podatki.wspolnik_tytul_nieustalony` nie miała wyjścia: tytuł ustawia się tylko od bieżącego miesiąca."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 8, 31)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul=None, chorobowa=False, jdg_do=date(2026, 8, 31))

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))

    assert wynik.rodzaj == "ZUA" and wynik.kod_tytulu == "054300"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.xml)
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"


def test_po_zakonczeniu_jdg_zza_bez_etatu_odmawia_ze_wskazaniem_zua(tmp_path, conn, kontekst):
    """Po zakończeniu JDG bez etatu składki społeczne wspólnika są obowiązkowe, więc ZZA (sama zdrowotna) odmawia
    i wskazuje ZUA. Bez wiersza `wspolnik_zgloszenie`."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 8, 31)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="jdg", chorobowa=None, jdg_do=date(2026, 8, 31))

    with pytest.raises(NieprawidloweDaneError) as zza:
        uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZZA", kod_przyczyny="", dzis=date(2026, 9, 3))
    assert zza.value.kod == "zus.zgloszenie_dane"
    assert "ZUA" in str(zza.value)
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_zgloszenie").fetchone()[0] == 0


# --- Końcówka kodu okresu właściciela wpisana przez człowieka: zgodna ze statusem albo odmowa ---
#
# Ręcznie: okres właściciela od 14.07.2026, a ZWUA za ostatni dzień 31.12.2026. Status to prawo (0 nie, 1 emerytura,
# 2 renta) i stopień (0 do 4), więc końcówka 02 w kodzie 05 10 02 znaczy „nie” i stopień 2. Status wpisany od 1.01.2026
# obowiązuje w lipcu i w grudniu 2026. Dane fikcyjne.

PESEL_WLASCICIELA_KONCOWKA = "75031500005"


def test_przerwane_zgloszenie_umowy_nie_zostawia_pliku_ani_wpisu(tmp_path, conn, kontekst):
    """Plik i wpis dziennika idą po commicie zgłoszenia. Przerwanie w transakcji nie zostawia ani pliku, ani wpisu."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    _dane_osoby(cfg, conn, kontekst)
    zapisane = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            zapisane.append(
                uslugi_zus.zgloszenie_zus(
                    cfg, conn, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4), kontekst=kontekst,
                )
            )
            raise RuntimeError("przerwanie")
    assert not zapisane[0].sciezka.exists()
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zgloszenie_zus_zapisane'").fetchone()[0] == 0


def test_przerwane_zgloszenie_wspolnika_nie_zostawia_pliku_ani_wpisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wspolnik_z_wlascicielem(cfg, conn, kontekst, tytul="wspolnik", chorobowa=False)
    zapisane = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            zapisane.append(
                uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))
            )
            raise RuntimeError("przerwanie")
    assert not zapisane[0].sciezka.exists()
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zgloszenie_zus_zapisane'").fetchone()[0] == 0


def _wlasciciel_z_kodem_okresu(
    conn: sqlite3.Connection,
    kod: str,
    *,
    do: date | None = None,
    zakres: tuple[str, ...] = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne"),
    prawo: str = "0",
    stopien: str = "0",
) -> tuple[int, int]:
    """Właściciel z jednym okresem o podanym kodzie i statusem od 1.01.2026. Zwraca (id osoby, id okresu)."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_KONCOWKA, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod,
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=zakres,
    )
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo=prawo, stopien=stopien, od_dnia=date(2026, 1, 1))
    conn.commit()
    return uid, podatki_ubezpieczenie.okresy_osoby(conn, uid)[0].id


def test_zua_i_zwua_wlasciciela_z_koncowka_02_bez_statusu_odmawiaja_bez_pliku_i_wpisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _uid, okres_id = _wlasciciel_z_kodem_okresu(conn, "05 10 02", do=date(2026, 12, 31))
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    with pytest.raises(NieprawidloweDaneError) as zua:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
        )
    assert zua.value.kod == "zus.zgloszenie_koncowka_kodu"
    komunikat = str(zua.value)
    assert "Kod tytułu 05 10 02 kończy się na 02" in komunikat
    assert "status osoby w 2026-07 to prawo do emerytury lub renty: nie, stopień niepełnosprawności: 0" in komunikat
    assert "`place osoba status --prawo nie --stopien 2 --od 2026-07-01`" in komunikat
    assert "Osoby i umowy" in komunikat and "Status osoby…" in komunikat

    with pytest.raises(NieprawidloweDaneError) as zwua:
        uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1))
    assert zwua.value.kod == "zus.zgloszenie_koncowka_kodu"
    assert "`place osoba status --prawo nie --stopien 2 --od 2026-12-01`" in str(zwua.value)

    with pytest.raises(NieprawidloweDaneError) as wskazany:
        uslugi_zus.wyrejestrowanie_zwua(
            cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1), okres_id=okres_id,
        )
    assert wskazany.value.kod == "zus.zgloszenie_koncowka_kodu"

    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))
    assert conn.execute("SELECT COUNT(*) FROM v_zlozenie").fetchone()[0] == 0


def test_kod_z_koncowka_zgodna_ze_statusem_idzie_do_zua_i_zwua(tmp_path, conn, kontekst):
    """Status 0 2 z kodem 05 10 02: ZUA z początku tytułu i ZWUA z końca niosą 051002. Ręcznie: prawo 0, stopień 2."""
    cfg = _cfg(tmp_path)
    _wlasciciel_z_kodem_okresu(conn, "05 10 02", do=date(2026, 12, 31), prawo="0", stopien="2")
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    zua = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
    )
    zwua = uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1))

    assert zua.kod_tytulu == "051002" and zwua.kod_tytulu == "051002"
    _zxsd_ok(cfg, zua.sciezka)
    _zxsd_ok(cfg, zwua.sciezka)
    zua_xml = etree.fromstring(zua.sciezka.read_bytes())
    assert zua_xml.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0510"
    assert zua_xml.findtext("k:ZUSZUA/k:V/k:p1/k:p2", namespaces=NS) == "0"
    assert zua_xml.findtext("k:ZUSZUA/k:V/k:p1/k:p3", namespaces=NS) == "2"
    zwua_xml = etree.fromstring(zwua.sciezka.read_bytes())
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p1", namespaces=NS) == "0510"
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p2", namespaces=NS) == "0"
    assert zwua_xml.findtext("k:ZUSZWUA/k:IV/k:p1/k:p3", namespaces=NS) == "2"


@pytest.mark.parametrize(("prawo", "stopien", "kod_pliku"), [("0", "0", "051000"), ("0", "2", "051002")])
def test_kod_05_10_00_idzie_jak_dotad_status_wypelnia_koncowke(tmp_path, conn, kontekst, prawo, stopien, kod_pliku):
    """Końcówka 00 nie jest wpisem do sprawdzenia: status ją wypełnia, jak przed zmianą. Status 0 0 daje 051000
    (ZUA i ZWUA powstają), status 0 2 daje 051002."""
    cfg = _cfg(tmp_path)
    _wlasciciel_z_kodem_okresu(conn, "05 10 00", do=date(2026, 12, 31), prawo=prawo, stopien=stopien)
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    zua = uslugi_zus.zgloszenie_zus(
        cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
    )
    zwua = uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 1, 1))

    assert zua.kod_tytulu == kod_pliku and zwua.kod_tytulu == kod_pliku
    _zxsd_ok(cfg, zua.sciezka)
    _zxsd_ok(cfg, zwua.sciezka)
    assert zua.sciezka.name == f"ZUA-wlasciciel-2026-07-14-{kod_pliku}.xml"
    assert zwua.sciezka.name == f"ZWUA-wlasciciel-2027-01-01-{kod_pliku}.xml"


def test_zza_wlasciciela_odmawia_bez_zgodnego_statusu_i_przechodzi_ze_zgodnym(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uid, _okres_id = _wlasciciel_z_kodem_okresu(conn, "05 10 02", zakres=("zdrowotne",))
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_do_ubezpieczen(cfg, conn, rodzaj="ZZA", umowa_id=None, dzis=date(2026, 7, 20))
    assert odmowa.value.kod == "zus.zgloszenie_koncowka_kodu"
    assert "`place osoba status --prawo nie --stopien 2 --od 2026-07-01`" in str(odmowa.value)
    assert not any(cfg.sciezka("eksport").glob("ZZA-*"))

    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="0", stopien="2", od_dnia=date(2026, 7, 1))
    conn.commit()
    wynik = uslugi_zus.zgloszenie_do_ubezpieczen(cfg, conn, rodzaj="ZZA", umowa_id=None, dzis=date(2026, 7, 20))
    assert wynik.kod_tytulu == "051002"
    _zxsd_ok(cfg, wynik.sciezka)


@pytest.mark.parametrize(("kod", "prawo", "stopien"), [("05 10 12", "emerytura", "2"), ("05 10 20", "renta", "0")])
def test_odmowa_nazywa_prawo_i_stopien_z_konca_kodu(tmp_path, conn, kontekst, kod, prawo, stopien):
    """Końcówka 12 to prawo 1 (emerytura) i stopień 2, końcówka 20 to prawo 2 (renta) i stopień 0. Polecenie
    podaje oba pola w słowach i cyfrach, jak przyjmuje `place osoba status`."""
    cfg = _cfg(tmp_path)
    _wlasciciel_z_kodem_okresu(conn, kod)
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
        )
    assert f"`place osoba status --prawo {prawo} --stopien {stopien} --od 2026-07-01`" in str(odmowa.value)


def test_koncowka_spoza_zalacznika_odmawia_bez_polecenia_statusu(tmp_path, conn, kontekst):
    """Końcówka 09 ma stopień 9, którego nie ma w zał. nr 24. Status go nie odda, więc odmowa każe poprawić kod,
    a nie wpisywać status."""
    cfg = _cfg(tmp_path)
    _wlasciciel_z_kodem_okresu(conn, "05 10 09")
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_WLASCICIELA_KONCOWKA)

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2026, 7, 20), kontekst=kontekst,
        )
    assert odmowa.value.kod == "zus.zgloszenie_koncowka_kodu"
    assert "Popraw kod tytułu" in str(odmowa.value)
    assert "place osoba status" not in str(odmowa.value)
    assert not any(cfg.sciezka("eksport").glob("ZUA-*"))
