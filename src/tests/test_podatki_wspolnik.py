"""Wspólnik jednoosobowej spółki z o.o.: okres w kartotece właściciela, składka zdrowotna za miesiąc
i zgłoszenia ZUA oraz ZWUA z kodem 05 43 00.

Liczby policzone ręcznie:

* składka zdrowotna za marzec 2027: przeciętne wynagrodzenie z IV kwartału 2026 r. to 9 000,00 zł (wartość
  z fikstury, bo program nie ma kwoty na 2027 r.); 100 % z art. 81 ust. 2za to podstawa 9 000,00 zł;
  9 % z art. 79 ust. 1 to 810,00 zł. Składka JDG jest osobna i w tym teście jej nie ma;
* ZUA od 1.03.2027 (poniedziałek): 1.03 + 7 dni = 8.03.2027 (poniedziałek), art. 36 ust. 4 ustawy o systemie
  ubezpieczeń społecznych;
* ZWUA z ostatnim dniem tytułu 30.06.2027 (środa): wyrejestrowanie z 1.07.2027, termin 30.06 + 7 dni = 7.07.2027
  (środa), art. 36 ust. 11.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.test_zus_kedu_platnika import _cfg

PESEL_WLASCICIELA = "75031500005"
NS = {"k": PRZESTRZEN_NAZW}


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wlasciciel(conn, *, z_jdg: bool = True) -> int:
    """Właściciel w kartotece. Z `z_jdg` ma okres działalności 05 10 00 od 14.07.2026, jak w gotowej firmie."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA, rola="wlasciciel"
    )
    if z_jdg:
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
    return uid


def _zxsd_ok(cfg, plik) -> None:
    from eliczydlo.core.xsd import WalidatorXSD

    wynik = WalidatorXSD(cfg.sciezka("xsd") / "kedu_5_7.xsd").waliduj(plik.read_bytes())
    assert wynik.ok, wynik.bledy


def test_skladka_zdrowotna_wspolnika_to_9_procent_przecietnego_bez_skladki_jdg(tmp_path, conn, przecietne_iv_kw):
    """Podstawa z fikstury 9 000,00 zł: 9 000,00 × 100 % × 9 % = 810,00 zł za marzec 2027. JDG zostaje z jednym okresem."""
    przecietne_iv_kw(2027, Decimal("9000"))
    uid = _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()

    wynik = podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, date(2027, 3, 1))

    assert wynik is not None
    assert wynik.miesiac == "2027-03"
    assert wynik.podstawa == Decimal("9000.00")
    assert wynik.skladka == Decimal("810.00")
    assert len(podatki_ubezpieczenie.okresy_osoby(conn, uid)) == 1


def test_skladka_wspolnika_bez_wartosci_na_rok_odmawia(tmp_path, conn, przecietne_iv_kw):
    """Brak kwoty przeciętnego wynagrodzenia na 2027 r.: odmowa, a nie wartość z innego roku."""
    przecietne_iv_kw(2027, None)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, date(2027, 3, 1))
    assert odmowa.value.kod == "podatki.brak_reguly"
    assert rr.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW in str(odmowa.value)


def test_procent_przecietnego_wspolnika_jest_w_rejestrze_z_podstawa(tmp_path):
    """Art. 81 ust. 2za: 100 %. Wartość idzie z rejestru reguł, nie ze stałej w kodzie."""
    reguła = rr.obowiazujaca(rr.ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO, date(2027, 1, 1))
    assert reguła.wartosc == Decimal("1")
    assert [(p.eli, p.jednostka) for p in reguła.podstawy] == [("DU/2004/2135", "art. 81 ust. 2za")]


def test_wspolnik_bez_jdg_odmawia_z_kodem_i_nie_zapisuje_okresu(tmp_path, conn):
    _wlasciciel(conn, z_jdg=False)

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)

    assert odmowa.value.kod == "podatki.wspolnik_bez_jdg"
    assert conn.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0


def test_wpis_1_marca_2027_daje_zua_z_kodem_wspolnika_i_terminem_8_marca(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_WSPOLNIK
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=False)
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2027, 3, 1), wspolnik=True,
    )

    assert wynik.rodzaj == "ZUA" and wynik.kod_tytulu == "054300"
    assert wynik.data == date(2027, 3, 1)
    assert wynik.termin == date(2027, 3, 8) and not wynik.po_terminie
    assert wynik.sciezka.name == "ZUA-wspolnik-2027-03-01-054300.xml"
    _zxsd_ok(cfg, wynik.sciezka)
    root = etree.fromstring(wynik.sciezka.read_bytes())
    # Wspólnik: I p1 zaznaczone, data powstania w VI p1 i VII p1, bez chorobowego (ani obowiązkowego, ani wniosku w VIII).
    assert root.findtext("k:ZUSZUA/k:I/k:p1", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:I/k:p3", NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p1", namespaces=NS) == "2027-03-01"
    assert root.find("k:ZUSZUA/k:VI/k:p4", NS) is None
    assert root.find("k:ZUSZUA/k:VIII", NS) is None
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0543"


def test_zua_wspolnika_przy_zbiegu_z_jdg_bez_tytulu_odmawia_bez_pliku(tmp_path, conn, kontekst):
    """Wpis 1.03.2027 nakłada się na JDG od 14.07.2026 i nie ma wybranego tytułu składek. ZUA nie wie, czy zgłosić
    składki społeczne z tytułu wspólnika, więc odmawia tym samym kodem co DRA i nie zapisuje pliku."""
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=None, kod_przyczyny="", dzis=date(2027, 3, 1), wspolnik=True,
        )

    assert odmowa.value.kod == podatki_wspolnik.KOD_TYTUL_NIEUSTALONY
    assert "--tytul-skladek" in str(odmowa.value)
    assert not (cfg.sciezka("eksport") / "ZUA-wspolnik-2027-03-01-054300.xml").exists()


def test_zza_wspolnika_zapisuje_zgloszenie_i_blokuje_poprawke_okresu(tmp_path, conn, kontekst):
    """Tytuł jdg w miesiącu wpisu daje ZZA. Po przygotowaniu pliku okresu nie da się poprawić, tak jak po ZUA,
    więc wiersz `wspolnik_zgloszenie` z rodzajem ZZA musi przejść przez CHECK tabeli."""
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_JDG
    )
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZZA", umowa_id=None, kod_przyczyny="", dzis=date(2027, 3, 1), wspolnik=True,
    )

    assert wynik.sciezka.name == "ZZA-wspolnik-2027-03-01-054300.xml"
    assert [tuple(w) for w in conn.execute("SELECT rodzaj FROM wspolnik_zgloszenie")] == [("ZZA",)]
    okres_id = podatki_wspolnik.okresy(conn)[0].id
    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 4, 1), obowiazuje_do=None)
    assert odmowa.value.kod == podatki_wspolnik.KOD_OKRES_ZGLOSZONY


def test_zwua_po_wykresleniu_z_terminem_7_lipca(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    podatki_wspolnik.zamknij_okres(conn, obowiazuje_do=date(2027, 6, 30))
    conn.commit()

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZWUA", umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 1), wspolnik=True,
    )

    assert wynik.rodzaj == "ZWUA" and wynik.kod_tytulu == "054300"
    assert wynik.data == date(2027, 7, 1)
    assert wynik.termin == date(2027, 7, 7)
    assert wynik.sciezka.name == "ZWUA-wspolnik-2027-07-01-054300.xml"
    _zxsd_ok(cfg, wynik.sciezka)


def test_zwua_przy_trwajacym_okresie_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="ZWUA", umowa_id=None, kod_przyczyny="100", dzis=date(2027, 7, 1), wspolnik=True,
        )
    assert odmowa.value.kod == "zus.zgloszenie_tytul_trwa"
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_nakladajacy_sie_okres_wspolnika_odmawia(tmp_path, conn):
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 4, 1), obowiazuje_do=None)
    assert odmowa.value.kod == "podatki.nakladanie_okresow_wspolnika"


def test_okres_wspolnika_nie_koliduje_z_okresem_jdg(tmp_path, conn):
    """Okres wspólnika i okres JDG tej samej osoby nakładają się w tym samym dniu: obie wpisy przechodzą."""
    uid = _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 7, 14), obowiazuje_do=None)
    conn.commit()

    assert len(podatki_ubezpieczenie.okresy_osoby(conn, uid)) == 1
    assert len(podatki_wspolnik.okresy(conn)) == 1


def test_zdrowotna_wspolnika_za_miesiac_niepelny_to_pelna_skladka(tmp_path, conn, przecietne_iv_kw):
    """Okres od 15.03.2027 do 20.03.2027 nachodzi na marzec, więc składka zdrowotna jest miesięczna i niepodzielna
    (art. 79 ust. 2): marzec daje 810,00 zł (9 000,00 × 9 %), a nie proporcję 810,00 × 17/31 = 444,19 zł.
    Luty bez okresu to brak składki."""
    przecietne_iv_kw(2027, Decimal("9000"))
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 15), obowiazuje_do=None)
    podatki_wspolnik.zamknij_okres(conn, obowiazuje_do=date(2027, 3, 20))
    conn.commit()

    assert podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, date(2027, 2, 1)) is None
    wynik = podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, date(2027, 3, 1))
    assert wynik is not None
    assert wynik.skladka == Decimal("810.00")


def test_wpis_w_srodku_miesiaca_z_etatem_daje_zero_skladek_spolecznych(conn):
    """Wpis wspólnika 15.03.2026 to pierwszy niepełny miesiąc. Etat za marzec równy minimalnemu wynagrodzeniu (4 806 zł)
    czyni składki społeczne dobrowolnymi (art. 9 ust. 1 u.s.u.s.): za marzec zero, bez odmowy, więc DRA i zeznanie
    wspólnika nie są blokowane."""
    uid = _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 3, 15), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_WSPOLNIK
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-03", miesiac_do=None, kwota=Decimal("4806.00")
    )
    conn.commit()

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    assert wynik.podstawa == Decimal("0.00")
    assert wynik.suma_do_zaplaty == Decimal("0.00")


def test_wpis_w_srodku_miesiaca_bez_etatu_przyjmuje_kwote_reczna(conn):
    """Ten sam wpis 15.03.2026 bez etatu: wspólnik podlega obowiązkowo, a za marzec program odmawia jako za
    pierwszy niepełny miesiąc. Wtedy kwota ręczna przechodzi i wraca w odliczeniu z `reczna=True`."""
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 3, 15), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_WSPOLNIK
    )
    conn.commit()

    with pytest.raises(skladki_spoleczne.OdmowaMiesiacaRecznego) as odmowa:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    assert odmowa.value.kod == podatki_wspolnik.KOD_MIESIAC_NIEPELNY

    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-03", kwota=Decimal("800.00"))
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-03")
    assert odliczenie.reczna is True
    assert odliczenie.odliczenie_pit == Decimal("800.00")


def test_zamkniecie_bez_otwartego_okresu_odmawia(tmp_path, conn):
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=date(2027, 6, 30))
    conn.commit()

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.zamknij_okres(conn, obowiazuje_do=date(2027, 7, 1))
    assert odmowa.value.kod == "podatki.wspolnik_brak_otwartego"


def test_zgloszenie_wspolnika_odmawia_zza_i_osoby_z_umowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_WSPOLNIK
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as zza:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="ZZA", umowa_id=None, kod_przyczyny="", dzis=date(2027, 3, 1), wspolnik=True,
        )
    assert zza.value.kod == "zus.zgloszenie_dane"

    with pytest.raises(NieprawidloweDaneError) as dwie_osoby:
        uslugi_zus.zgloszenie_zus(
            cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=7, kod_przyczyny="", dzis=date(2027, 3, 1), wspolnik=True,
        )
    assert dwie_osoby.value.kod == "zus.zgloszenie_dane"


def test_usluga_zapisu_okresu_wpisuje_dziennik_i_odmawia_bez_kpir(tmp_path, conn, kontekst):
    """Usługa (ta sama dla CLI, okna i strony): zapis z dziennikiem zdarzeń; bez KPiR (spółka) odmowa z bramy."""
    _wlasciciel(conn)
    cfg = _cfg(tmp_path, forma="jdg")

    id_okresu, uwagi = uslugi_podatki.zapisz_okres_wspolnika(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2027-03-01", obowiazuje_do_tekst=None
    )
    conn.commit()

    assert id_okresu == 1
    assert uwagi == ()
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_zapisany'"
    ).fetchall()
    assert len(wpisy) == 1

    with pytest.raises(KonfiguracjaError):
        uslugi_podatki.zapisz_okres_wspolnika(
            _cfg(tmp_path / "spolka", forma="sp_zoo"), conn, kontekst=kontekst,
            obowiazuje_od_tekst="2027-03-01", obowiazuje_do_tekst=None,
        )


def test_opis_skladki_podaje_kwote_i_odrebnosc_od_jdg(tmp_path, conn, przecietne_iv_kw):
    przecietne_iv_kw(2027, Decimal("9000"))
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    wynik = uslugi_podatki.skladka_zdrowotna_wspolnika(cfg, conn, miesiac="2027-03")
    assert wynik is not None
    tekst = uslugi_podatki.opis_skladki_zdrowotnej_wspolnika(wynik)

    assert tekst.startswith("Składka zdrowotna wspólnika za 2027-03: 810,00 zł")
    assert "Odrębnie od składki JDG" in tekst
    assert uslugi_podatki.skladka_zdrowotna_wspolnika(cfg, conn, miesiac="2027-02") is None


def test_tytul_skladek_trafia_do_najnowszego_okresu(tmp_path, conn, kontekst):
    """Okres zamknięty w sierpniu zostaje bez wyboru; wybór `wspolnik` idzie do okresu, który trwa."""
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 7, 1), obowiazuje_do=date(2026, 8, 31))
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None)
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    komunikat = uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        cfg, conn, kontekst=kontekst, tytul_skladek_tekst="wspolnik"
    )
    conn.commit()

    tytuly = {
        o.obowiazuje_od: podatki_wspolnik.tytul_skladek_na_miesiac(conn, o.id, o.obowiazuje_od)
        for o in podatki_wspolnik.okresy(conn)
    }
    assert tytuly == {date(2026, 9, 1): "wspolnik", date(2026, 7, 1): None}
    assert komunikat.startswith("Zapisano tytuł składek w okresie wspólnika nr 2 od ")
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_tytul_skladek'"
    ).fetchone()[0]
    assert wpisy == 1


def test_zmiana_tytulu_dziala_od_biezacego_miesiaca(conn):
    """JDG od marca 2027, zmiana na wspólnika 15.07.2027: od lipca wspólnik, marzec-czerwiec zostają przy JDG.
    Zmiana tytułu działa od miesiąca wyboru, nie wstecz."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek="jdg"
    )
    conn.commit()

    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2027, 7, 15))
    conn.commit()

    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 3, 1)) == "jdg"
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 6, 1)) == "jdg"
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 7, 1)) == "wspolnik"
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2028, 1, 1)) == "wspolnik"


def test_pierwszy_wybor_tytulu_obowiazuje_od_poczatku_okresu(conn):
    """Okres od marca 2027 bez tytułu: pierwszy wybór w lipcu obowiązuje od marca, bo nie było czego zmieniać."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    conn.commit()
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 3, 1)) is None

    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2027, 7, 15))
    conn.commit()

    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 3, 1)) == "wspolnik"


def test_tytul_od_poczatku_okresu_zmienia_miesiac_od_poczatku(conn):
    """Okres od 1.03.2026, tytuł JDG wybrany 10.07.2026. Wybór wspólnika z 5.08.2026 od początku okresu obowiązuje
    od marca, a nie od sierpnia jak zwykła zmiana. Przed poprawką funkcja nie przyjmowała `od_poczatku`."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    conn.commit()
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    conn.commit()

    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2026, 8, 5), od_poczatku=True)
    conn.commit()

    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2026, 3, 1)) == "wspolnik"


def test_zwykla_zmiana_tytulu_w_komunikacie_podaje_miesiac_od_ktorego_dziala(tmp_path, conn, kontekst):
    """Okres od 1.03.2026, tytuł JDG wybrany 10.07.2026, zwykła zmiana 5.08.2026: zdanie mówi, że działa od 2026-08,
    a marzec–lipiec zostają przy JDG. Przed poprawką usługa zwracała numer okresu, nie zdanie."""
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    conn.commit()
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    komunikat = uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        cfg, conn, kontekst=kontekst, tytul_skladek_tekst="wspolnik", dzis=date(2026, 8, 5)
    )

    assert "2026-08" in komunikat
    assert "wcześniejsze miesiące zostają przy poprzednim" in komunikat


def test_przygotowane_zua_blokuje_poprawe_bez_flagi_a_flaga_zdejmuje_zgloszenie(tmp_path, conn, kontekst):
    """Okres od 1.03.2026 z przygotowanym ZUA. Poprawa początku na 15.03 bez flagi odmawia jak dotąd. Z flagą
    zgłoszenie znika z bazy, a plik dostaje nazwę `.nieaktualny`. Przed poprawką nie było tej drogi wyjścia."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    plik = tmp_path / "ZUA.xml"
    plik.write_text("<zgloszenie/>", encoding="utf-8")
    conn.execute(
        "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZUA', ?)", (okres_id, str(plik))
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.popraw_okres_wspolnika(
            cfg, conn, kontekst=kontekst, okres_id=okres_id,
            obowiazuje_od_tekst="2026-03-15", obowiazuje_do_tekst="",
        )
    assert blad.value.kod == podatki_wspolnik.KOD_OKRES_ZGLOSZONY
    assert "--zgloszenie-nieaktualne" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_zgloszenie").fetchone()[0] == 1

    uslugi_podatki.popraw_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id,
        obowiazuje_od_tekst="2026-03-15", obowiazuje_do_tekst="",
        zgloszenie_niewyslane_albo_skorygowane=True,
    )
    conn.commit()

    assert [o.obowiazuje_od for o in podatki_wspolnik.okresy(conn)] == [date(2026, 3, 15)]
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_zgloszenie").fetchone()[0] == 0
    assert not plik.exists()
    assert plik.with_name("ZUA.xml.nieaktualny").exists()


def test_zmiana_tytulu_po_wykresleniu_odmawia_bez_zapisu(conn):
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=date(2027, 6, 30), tytul_skladek="jdg"
    )
    conn.commit()

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2027, 7, 1))
    assert odmowa.value.kod == podatki_wspolnik.KOD_TYTUL_PO_OKRESIE
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_tytul_skladek WHERE tytul_skladek = 'wspolnik'").fetchone()[0] == 0


def test_poprawka_okresu_po_przygotowaniu_zus_odmawia_bez_zmian(conn):
    """ZUA za 2027-03-01 przygotowana: poprawka daty odmawia i daty w bazie zostają (2027-03-01)."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek="jdg"
    )
    conn.execute(
        "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZUA', 'ZUA-wspolnik-2027-03-01.xml')",
        (okres_id,),
    )
    conn.commit()

    with pytest.raises(PodatkiError) as odmowa:
        podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 4, 1), obowiazuje_do=None)
    assert odmowa.value.kod == podatki_wspolnik.KOD_OKRES_ZGLOSZONY
    assert conn.execute("SELECT obowiazuje_od FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == "2027-03-01"


def test_niska_warstwa_poprawki_okresu_pyta_o_potwierdzenie_dra_zamiast_odmawiac_na_stale(conn, kontekst):
    """Okres od 10.03.2026, DRA za 2026-03 złożona. Niższa warstwa `popraw_okres` ma odmówić bez potwierdzenia
    korekty DRA (kod `korekta_dra_bez_potwierdzenia`, ten sam co w usługach), a z potwierdzeniem zapisać nowy
    początek 2026-03-20. Na starym kodzie gałąź DRA odmawia zawsze (`KOD_OKRES_ZGLOSZONY`), więc potwierdzenie
    nic nie zmienia i asercja na zapis pada."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 10), obowiazuje_do=None)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-03", zlozono="2026-04-10 10:00"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2026, 3, 20), obowiazuje_do=None)
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert conn.execute("SELECT obowiazuje_od FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == "2026-03-10"

    podatki_wspolnik.popraw_okres(
        conn, okres_id=okres_id, obowiazuje_od=date(2026, 3, 20), obowiazuje_do=None, potwierdzam_korekte_dra=True
    )
    conn.commit()
    assert conn.execute("SELECT obowiazuje_od FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == "2026-03-20"


def test_poprawka_okresu_bez_zgloszenia_przesuwa_tytul_z_poczatkiem(conn):
    """Zły dzień wpisu 2027-03-01 zamiast 2027-04-01 (bez zgłoszenia): po poprawie tytuł JDG jest od kwietnia."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek="jdg"
    )
    conn.commit()

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 4, 1), obowiazuje_do=None)
    conn.commit()

    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 3, 1)) is None
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 4, 1)) == "jdg"


def test_usuniecie_okresu_bez_zgloszenia_kasuje_tytul_razem_z_okresem(conn):
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek="jdg"
    )
    conn.commit()

    podatki_wspolnik.usun_okres(conn, okres_id=okres_id)
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_tytul_skladek").fetchone()[0] == 0


def test_tytul_skladek_spoza_listy_odmawia_bez_zapisu(tmp_path, conn):
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None)
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg_i_wspolnik", dzis=date(2026, 9, 1))
    assert odmowa.value.kod == podatki_wspolnik.KOD_TYTUL_WARTOSC
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_tytul_skladek").fetchone()[0] == 0


def _tytuly(conn, okres_id: int) -> list[tuple[str, str]]:
    # sqlite3.Row nie równa się krotce, więc wiersze zamieniamy na krotki przed porównaniem.
    return [tuple(w) for w in conn.execute(
        "SELECT od_miesiaca, tytul_skladek FROM wspolnik_tytul_skladek WHERE okres_id = ? ORDER BY od_miesiaca",
        (okres_id,),
    ).fetchall()]


def _okres_jdg_potem_wspolnik(conn) -> int:
    """JDG od 1.01.2027, a od 1.03.2027 wybór `wspolnik` (ustawiony 10.03.2027): dwa wiersze tytułu, styczeń i marzec."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_JDG
    )
    conn.commit()
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek=podatki_wspolnik.TYTUL_WSPOLNIK, dzis=date(2027, 3, 10))
    conn.commit()
    assert _tytuly(conn, okres_id) == [("2027-01-01", "jdg"), ("2027-03-01", "wspolnik")]
    return okres_id


def test_przesuniecie_poczatku_w_przod_na_polowe_miesiaca_zwija_tytul(conn):
    """Początek z 1.01 na 15.03.2027: wiersz stycznia zwija się w marcowy i zostaje `wspolnik`. Przed poprawką
    wiersz stycznia wpadał na zajęty marzec (UNIQUE), więc poprawka odmawiała surowym błędem bazy."""
    okres_id = _okres_jdg_potem_wspolnik(conn)

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 3, 15), obowiazuje_do=None)
    conn.commit()

    assert _tytuly(conn, okres_id) == [("2027-03-01", "wspolnik")]
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 3, 1)) == "wspolnik"


def test_przesuniecie_poczatku_w_przod_na_maj_bierze_tytul_z_marca(conn):
    """Początek z 1.01 na 1.05.2027: zmiana z marca obowiązuje też w maju, więc tytuł od maja to `wspolnik`.
    Przed poprawką wiersz stycznia przeskakiwał na maj i w maju wygrywał `jdg` złego okresu."""
    okres_id = _okres_jdg_potem_wspolnik(conn)

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 5, 1), obowiazuje_do=None)
    conn.commit()

    assert _tytuly(conn, okres_id) == [("2027-05-01", "wspolnik")]
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 5, 1)) == "wspolnik"
    assert podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres_id, date(2027, 6, 1)) == "wspolnik"


def test_przesuniecie_poczatku_wstecz_przenosi_tytul_jak_dotad(conn):
    """Początek z 1.03 wstecz na 10.02.2027: wiersz tytułu idzie na luty, tak jak przed poprawką."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None, tytul_skladek=podatki_wspolnik.TYTUL_JDG
    )
    conn.commit()

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 2, 10), obowiazuje_do=None)
    conn.commit()

    assert _tytuly(conn, okres_id) == [("2027-02-01", "jdg")]


def test_zmiana_samego_konca_okresu_nie_rusza_zapisow_tytulu(conn):
    """Zmienia się tylko wykreślenie (30.06.2027): początek i oba wiersze tytułu zostają bez zmian."""
    okres_id = _okres_jdg_potem_wspolnik(conn)

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=date(2027, 6, 30))
    conn.commit()

    assert _tytuly(conn, okres_id) == [("2027-01-01", "jdg"), ("2027-03-01", "wspolnik")]
    okres = podatki_wspolnik.okresy(conn)[0]
    assert okres.obowiazuje_do == date(2027, 6, 30)


def test_przesuniecie_poczatku_w_przod_zwija_zmiany_chorobowej(conn):
    """Odpowiedź z początku `nie`, zmiana na `tak` od 1.02, zmiana na `nie` od 1.04.2027. Początek na 15.03:
    odpowiedź z początku staje się `tak` (ta z lutego), wiersz lutego znika, kwietniowy zostaje. Miesiące od marca
    mają te same odpowiedzi co przedtem: marzec tak, kwiecień nie."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
    conn.commit()
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=False)
    podatki_wspolnik.zapisz_zmiane_chorobowej(conn, okres_id=okres_id, od=date(2027, 2, 1), chorobowa=True)
    podatki_wspolnik.zapisz_zmiane_chorobowej(conn, okres_id=okres_id, od=date(2027, 4, 1), chorobowa=False)
    conn.commit()

    podatki_wspolnik.popraw_okres(conn, okres_id=okres_id, obowiazuje_od=date(2027, 3, 15), obowiazuje_do=None)
    conn.commit()

    okres = podatki_wspolnik.okresy(conn)[0]
    assert okres.chorobowa is True
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ((date(2027, 4, 1), False),)
    assert podatki_wspolnik.chorobowa_w_miesiacu(conn, okres, date(2027, 3, 1)) is True
    assert podatki_wspolnik.chorobowa_w_miesiacu(conn, okres, date(2027, 4, 1)) is False


def test_usluga_poprawy_zapisuje_okres_zwiniety_tytul_i_dziennik(tmp_path, conn, kontekst):
    """Usługa (CLI, okno i strona): poprawka początku w przód zwija tytuł i zostawia ślad `okres_wspolnika_poprawiony`."""
    okres_id = _okres_jdg_potem_wspolnik(conn)
    cfg = _cfg(tmp_path, forma="jdg")

    uslugi_podatki.popraw_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id, obowiazuje_od_tekst="2027-03-15", obowiazuje_do_tekst=""
    )
    conn.commit()

    assert _tytuly(conn, okres_id) == [("2027-03-01", "wspolnik")]
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_poprawiony'"
    ).fetchone()[0]
    assert wpisy == 1


def _okres_od_stycznia_z_dra_za_lipiec(conn, kontekst) -> int:
    """JDG od 14.07.2026 jak w gotowej firmie, okres wspólnika od 1.01.2026 bez końca i złożona DRA za lipiec 2026."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-07", zlozono="2026-08-10 10:00"
    )
    conn.commit()
    return okres_id


def test_zamkniecie_okresu_wspolnika_bez_potwierdzenia_korekty_dra_odmawia(tmp_path, conn, kontekst):
    """Zamknięcie 30.06.2026 okresu od 1.01.2026 zmienia pokrycie tylko lipca (cały, potem brak); czerwiec zostaje cały.
    Lipiec ma złożoną DRA, więc bez potwierdzenia odmowa z kodem i okres zostaje otwarty. Z potwierdzeniem zapis
    i w dzienniku miesiąc 2026-07."""
    okres_id = _okres_od_stycznia_z_dra_za_lipiec(conn, kontekst)
    cfg = _cfg(tmp_path, forma="jdg")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_podatki.zamknij_okres_wspolnika(cfg, conn, kontekst=kontekst, obowiazuje_do_tekst="2026-06-30")
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-07" in str(odmowa.value)
    assert conn.execute("SELECT obowiazuje_do FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] is None

    wynik_id, uwagi = uslugi_podatki.zamknij_okres_wspolnika(
        cfg, conn, kontekst=kontekst, obowiazuje_do_tekst="2026-06-30", potwierdzam_korekte_dra=True
    )
    conn.commit()
    assert wynik_id == okres_id
    assert uwagi == ("Za miesiące 2026-07 trzeba złożyć korektę DRA; program jej nie składa.",)
    assert conn.execute("SELECT obowiazuje_do FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == "2026-06-30"
    dane_po = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_zamkniety'"
    ).fetchone()[0]
    assert json.loads(dane_po)["miesiace_do_korekty_dra"] == ["2026-07"]


def test_usuniecie_okresu_wspolnika_z_wplata_w_miesiacu_bez_potwierdzenia_odmawia(tmp_path, conn, kontekst):
    """Okres od 1.01.2026 bez końca i wpłata składki za lipiec 2026 bez DRA: usunięcie zmienia pokrycie lipca
    (cały na brak), więc bez potwierdzenia odmowa i okres zostaje. Z potwierdzeniem okres znika."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("400.00"),
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_podatki.usun_okres_wspolnika(cfg, conn, kontekst=kontekst, okres_id=okres_id)
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert conn.execute("SELECT COUNT(*) FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == 1

    uslugi_podatki.usun_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id, potwierdzam_korekte_dra=True
    )
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0


def test_przesuniecie_poczatku_w_rozliczonym_miesiacu_odmawia_bez_potwierdzenia(tmp_path, conn, kontekst):
    """Okres wspólnika od 10.03.2026 bez końca, DRA za marzec 2026 złożona. Przesunięcie początku na 20.03.2026 zmienia
    dni marca objęte okresem z 22 (10.–31.) na 12 (20.–31.). Miesiąc dalej jest częściowo objęty, więc sam stan
    miesiąca się nie zmienia, a liczba dni tak. Bez potwierdzenia odmowa z kodem i okres zostaje od 10.03.
    Z potwierdzeniem zapis i uwaga o korekcie marca."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 10), obowiazuje_do=None)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-03", zlozono="2026-04-10 10:00"
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_podatki.popraw_okres_wspolnika(
            cfg, conn, kontekst=kontekst, okres_id=okres_id, obowiazuje_od_tekst="2026-03-20", obowiazuje_do_tekst=""
        )
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-03" in str(odmowa.value)
    assert conn.execute("SELECT obowiazuje_od FROM okres_wspolnika WHERE id = ?", (okres_id,)).fetchone()[0] == "2026-03-10"

    wynik_id, uwagi = uslugi_podatki.popraw_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        obowiazuje_od_tekst="2026-03-20",
        obowiazuje_do_tekst="",
        potwierdzam_korekte_dra=True,
    )
    conn.commit()
    assert wynik_id == okres_id
    assert uwagi == ("Za miesiące 2026-03 trzeba złożyć korektę DRA; program jej nie składa.",)


def test_zamkniecie_okresu_oznacza_plik_dra_wlasciciela_nieaktualnym(tmp_path, conn, kontekst):
    """Okres wspólnika od 1.01.2026 bez końca, składka społeczna właściciela wpłacona za lipiec 2026, DRA za lipiec nie
    złożona, a na dysku leży plik DRA właściciela `2026-07-dra-01-kedu.xml`. Zamknięcie 30.06.2026 przelicza lipiec, więc
    z potwierdzeniem plik zmienia nazwę na `.nieaktualny`, a pod pierwotną nazwą nie zostaje nic.
    Bez potwierdzenia odmowa i plik bez zmian."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("100.00"),
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")
    plik = cfg.sciezka("biezace") / "2026" / "zus" / "2026-07-dra-01-kedu.xml"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(b"<dra/>")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_podatki.zamknij_okres_wspolnika(cfg, conn, kontekst=kontekst, obowiazuje_do_tekst="2026-06-30")
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert plik.is_file()

    wynik_id, uwagi = uslugi_podatki.zamknij_okres_wspolnika(
        cfg, conn, kontekst=kontekst, obowiazuje_do_tekst="2026-06-30", potwierdzam_korekte_dra=True
    )
    conn.commit()
    assert wynik_id == okres_id
    assert uwagi == ("Za miesiące 2026-07 trzeba złożyć korektę DRA; program jej nie składa.",)
    assert not plik.exists()
    assert plik.with_name(plik.name + ".nieaktualny").read_bytes() == b"<dra/>"


def test_zdjecie_zgloszenia_mowi_co_zdjeto_i_ze_trzeba_przygotowac_nowe(tmp_path, conn, kontekst):
    """Okres od 1.03.2026 z przygotowanym ZUA; poprawka początku na 15.03 z flagą zdejmuje zgłoszenie. Ręcznie: jeden
    plik ZUA, więc jedno zdanie: „Zdjęto ZUA za ten okres; plik ZUA.xml.nieaktualny. Przygotuj zgłoszenie ponownie.”
    Przed poprawką komunikat mówił tylko o nowej dacie, bez tego, co zdjęto, więc asercja na tekst padała."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    plik = tmp_path / "ZUA.xml"
    plik.write_text("<zgloszenie/>", encoding="utf-8")
    conn.execute(
        "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZUA', ?)", (okres_id, str(plik))
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    _, uwagi = uslugi_podatki.popraw_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id,
        obowiazuje_od_tekst="2026-03-15", obowiazuje_do_tekst="",
        zgloszenie_niewyslane_albo_skorygowane=True,
    )

    assert uwagi[0] == "Zdjęto ZUA za ten okres; plik ZUA.xml.nieaktualny. Przygotuj zgłoszenie ponownie."


def test_poprawa_od_poczatku_w_korekcie_dra_wymienia_tylko_miesiace_z_inna_odpowiedzia(tmp_path, conn, kontekst):
    """Okres od 1.03.2026, tytuł `jdg` wybrany 10.07.2026 (obowiązuje od marca), potem zwykła zmiana na `wspolnik`
    od 1.08.2026. Wpłaty składek za marzec i sierpień. Poprawka od początku na `jdg` zmienia tylko sierpień,
    bo marzec już ma `jdg`. Komunikat ma wymienić wyłącznie 2026-08. Przed poprawką lista brała wszystkie
    rozliczone miesiące okresu, czyli 2026-03 i 2026-08, więc asercja na samo 2026-08 padała."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2026, 8, 5))
    for okres in ("2026-03", "2026-08"):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2026, 9, 10),
            okres=okres,
            kwota=Decimal("100.00"),
        )
    conn.commit()
    okres = podatki_wspolnik.okres_do_zgloszenia(conn)

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_podatki.ustaw_tytul_skladek_wspolnika(
            _cfg(tmp_path, forma="jdg"), conn, kontekst=kontekst, tytul_skladek_tekst="jdg", dzis=date(2026, 9, 1), od_poczatku=True
        )
    assert odmowa.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-08" in str(odmowa.value)
    assert "2026-03" not in str(odmowa.value)
    assert okres.id == okres_id


def test_poprawa_od_poczatku_bez_zmiany_miesiaca_nie_wymaga_korekty(tmp_path, conn, kontekst):
    """Okres od 1.03.2026, tytuł `jdg` ustawiony 10.07.2026 i wpłata za marzec. Poprawka od początku na `jdg`
    nie zmienia niczego (wszystkie miesiące już mają `jdg`), więc lista do korekty jest pusta i zdanie nie ma
    dopisku o korekcie DRA. Przed poprawką dopisek pojawiał się dla każdej wpłaty w okresie."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-03",
        kwota=Decimal("100.00"),
    )
    conn.commit()

    zdanie = uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        _cfg(tmp_path, forma="jdg"), conn, kontekst=kontekst, tytul_skladek_tekst="jdg", od_poczatku=True,
        potwierdzam_korekte_dra=False, dzis=date(2026, 9, 1),
    )

    assert "korektę DRA" not in zdanie
    assert zdanie == (
        f"Zapisano tytuł składek w okresie wspólnika nr {okres_id} od 2026-03, wcześniejsze miesiące zostają przy poprzednim."
    )


def test_zdjecie_zgloszenia_nie_zostawia_nieaktualnego_pliku_bez_komunikatu(tmp_path, conn, kontekst):
    """Komunikat o zdjęciu zgłoszenia mówi o każdym pliku osobno. Przy dwóch zgłoszeniach (ZUA i ZZA) za jeden okres
    zdanie wymienia oba pliki, każdy z dopiskiem `.nieaktualny`, i prosi o przygotowanie obu ponownie."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    zua = tmp_path / "ZUA.xml"
    zza = tmp_path / "ZZA.xml"
    zua.write_text("<zgloszenie/>", encoding="utf-8")
    zza.write_text("<zgloszenie/>", encoding="utf-8")
    conn.execute(
        "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZUA', ?), (?, 'ZZA', ?)",
        (okres_id, str(zua), okres_id, str(zza)),
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")

    _, uwagi = uslugi_podatki.popraw_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id,
        obowiazuje_od_tekst="2026-03-15", obowiazuje_do_tekst="",
        zgloszenie_niewyslane_albo_skorygowane=True,
    )

    assert uwagi[0] == "Zdjęto ZUA za ten okres; plik ZUA.xml.nieaktualny. Przygotuj zgłoszenie ponownie."
    assert uwagi[1] == "Zdjęto ZZA za ten okres; plik ZZA.xml.nieaktualny. Przygotuj zgłoszenie ponownie."
    assert len(uwagi) == 2


def test_odmowa_od_poczatku_za_dra_nazywa_pole_w_oknie_i_na_stronie(conn):
    """Odmowa zmiany tytułu od początku za złożoną DRA mówi, którego zaznaczenia użyć w oknie i na stronie
    (`Popraw tytuł od początku okresu`), a nie tylko flagę CLI. Przed poprawką komunikat pisał wyłącznie
    o `--od-poczatku`, więc użytkownik ze strony nie wiedział, co odznaczyć."""
    _wlasciciel(conn)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst_testowy("t"), kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-05", zlozono="2026-06-10 10:00"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        podatki_wspolnik.sprawdz_dra_przed_zmiana_tytulu_od_poczatku(conn, podatki_wspolnik.okres_do_zgloszenia(conn))

    assert "Popraw tytuł od początku okresu" in str(odmowa.value)
    assert "--od-poczatku" in str(odmowa.value)


def test_poprawa_od_poczatku_oznacza_niezlozona_dra_za_zmieniony_miesiac(tmp_path, conn, kontekst):
    """Okres od 1.03.2026, tytuł `jdg` ustawiony 10.07.2026, potem zwykła zmiana na `wspolnik` od 1.08.2026.
    Za sierpień wpłata składek i przygotowany, niezłożony plik DRA. Poprawka od początku na `jdg` z potwierdzeniem
    zmienia tylko sierpień (tam był `wspolnik`), więc plik DRA za sierpień dostaje nazwę `.nieaktualny`, a zdanie
    wymienia 2026-08 z prośbą o korektę. Za marzec, którego tytuł się nie zmienia, plik zostaje nietknięty.
    Przed poprawką oznaczenie w ogóle nie następowało przy zmianie od początku, więc asercja na nazwę pliku padała."""
    _wlasciciel(conn)
    okres_id = podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="jdg", dzis=date(2026, 7, 10))
    podatki_wspolnik.ustaw_tytul_skladek(conn, tytul_skladek="wspolnik", dzis=date(2026, 8, 5))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("100.00"),
    )
    conn.commit()
    cfg = _cfg(tmp_path, forma="jdg")
    plik_sierpnia = cfg.sciezka("biezace") / "2026" / "zus" / "2026-08-dra-01-kedu.xml"
    plik_marca = cfg.sciezka("biezace") / "2026" / "zus" / "2026-03-dra-01-kedu.xml"
    for plik in (plik_sierpnia, plik_marca):
        plik.parent.mkdir(parents=True, exist_ok=True)
        plik.write_bytes(b"<dra/>")

    zdanie = uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        cfg, conn, kontekst=kontekst, tytul_skladek_tekst="jdg", od_poczatku=True,
        potwierdzam_korekte_dra=True, dzis=date(2026, 9, 1),
    )
    conn.commit()

    assert zdanie == (
        f"Zapisano tytuł składek w okresie wspólnika nr {okres_id} od początku okresu (2026-03). "
        "Za miesiące 2026-08 trzeba złożyć korektę DRA; program jej nie składa."
    )
    assert not plik_sierpnia.exists()
    assert plik_sierpnia.with_name(plik_sierpnia.name + ".nieaktualny").read_bytes() == b"<dra/>"
    assert plik_marca.is_file()
