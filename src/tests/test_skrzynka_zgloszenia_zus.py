"""Skrzynka pracy pokazuje terminy zgłoszeń ZUS: ZUA z umowy płacowej i ZWUA właściciela przy zakończeniu JDG.

Terminy liczone ręcznie z art. 36 ust. 4 i 11 ustawy o systemie ubezpieczeń społecznych (7 dni, z przesunięciem
z soboty albo dnia wolnego na następny dzień roboczy):

* umowa od 4.01.2027 (poniedziałek): 4.01 + 7 dni = 11.01.2027;
* umowa od 2.01.2027 (sobota): 2.01 + 7 dni = 9.01.2027, sobota, przesunięte na poniedziałek 11.01.2027;
* działalność zakończona 30.09.2027 (czwartek): wyrejestrowanie z 1.10.2027, termin 30.09 + 7 dni = 7.10.2027.

Pozycja znika, gdy plik zgłoszenia, który program wytworzył, jest odnotowany w rejestrze złożeń jako złożony.
"""

from __future__ import annotations

import hashlib
from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import oznacz_podmiot
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.test_place_lista import PESEL_PRACOWNIK
from tests.test_zus_kedu_platnika import _cfg
from tests.test_zus_zgloszenie_umowa import _dane_osoby, _umowa, _zlecenie_w_zbiegu

PESEL_WLASCICIEL = "75031500005"
PESEL_ZARZAD = "76010100003"  # 1976-01-01, jak w test_zus_kedu_platnika.py


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zua_umowy(terminy, umowa_id: int) -> list:
    return [t for t in terminy if t.opis.startswith(f"ZUS ZUA, umowa nr {umowa_id} ")]


def _zza_umowy(terminy, umowa_id: int) -> list:
    return [t for t in terminy if t.opis.startswith(f"ZUS ZZA, umowa nr {umowa_id} ")]


def _zwua(terminy) -> list:
    return [t for t in terminy if t.opis.startswith("ZUS ZWUA")]


def _jdg_z_okresem(tmp_path, conn, *, koniec: date | None, okres_do: date | None = None):
    """JDG z właścicielem w kartotece (okres 05 10 od 14.07.2026) i końcem działalności w configu."""
    cfg = _cfg(tmp_path, forma="jdg")
    if koniec is not None:
        cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = koniec
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=okres_do,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("zdrowotne",),
    )
    conn.commit()
    return cfg


@pytest.mark.parametrize("forma", ["sp_zoo", "jdg"])
def test_umowa_od_4_stycznia_pokazuje_zua_do_11_stycznia(tmp_path, conn, kontekst, forma):
    """Ta sama pozycja w obu torach: spółka (księgi handlowe) i JDG (KPiR)."""
    cfg = _cfg(tmp_path, forma=forma)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")

    przed_terminem = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 20))
    assert [t.data for t in _zua_umowy(przed_terminem, umowa_id)] == [date(2027, 1, 11)]

    terminy = _zua_umowy(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 4)), umowa_id)
    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2027, 1, 11), date(2027, 1, 11))]
    assert f"python -m eliczydlo zus zgloszenie --rodzaj ZUA --umowa {umowa_id}" in terminy[0].opis


def test_umowa_od_2_stycznia_termin_9_stycznia_w_sobote_przesuwa_sie_na_11_stycznia(tmp_path, conn, kontekst):
    """Koniec terminu 9.01.2027 przypada na sobotę, więc termin przechodzi na poniedziałek 11.01 (niedziela 10.01
    też jest dniem wolnym). Program pokazuje datę przesuniętą i ustawową 9.01, jak przy każdym przesunięciu."""
    cfg = _cfg(tmp_path)
    assert date(2027, 1, 2).weekday() == 5 and date(2027, 1, 9).weekday() == 5
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-02")

    terminy = _zua_umowy(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 2)), umowa_id)

    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2027, 1, 11), date(2027, 1, 9))]


def test_termin_zua_minely_niezlozony_zostaje_po_terminie(tmp_path, conn, kontekst):
    """Umowa od 4.01.2027, termin 11.01. Od 12.01 to nie jest już termin (minal), ale niezłożone ZUA zostaje
    zaległością „Po terminie”: Skrzynka i Pulpit czytają `uslugi.zaleglosci`. Skutek liczony ręcznie: 12.01 - 11.01 = 1 dzień."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 12))
    assert _zua_umowy(terminy, umowa_id) == []

    zalegle = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 12)).pozycje
    pozycje = [p for p in zalegle if p.obowiazek == f"ZUS ZUA, umowa nr {umowa_id}"]
    assert [(p.czego_brak, p.termin, p.dni_po_terminie) for p in pozycje] == [("złożenie", date(2027, 1, 11), 1)]


def test_zlozony_plik_po_terminie_zdejmuje_zaleglosc(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4),
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-12", sha256_pliku=wynik.sha256
    )

    zalegle = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 12)).pozycje
    assert [p for p in zalegle if p.obowiazek == f"ZUS ZUA, umowa nr {umowa_id}"] == []


def test_zwua_wlasciciela_w_sobote_przesuniety_na_poniedzialek(tmp_path, conn):
    """Koniec działalności 25.09.2027 (sobota). Ostatni dzień tytułu + 7 dni = 2.10.2027 (sobota), więc
    termin to poniedziałek 4.10.2027 (art. 57 § 4 KPA). `data_ustawowa` zostaje 2.10."""
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 25))
    assert date(2027, 9, 25).weekday() == 5 and date(2027, 10, 2).weekday() == 5

    zwua = _zwua(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 9, 26)))

    assert [(t.data, t.data_ustawowa) for t in zwua] == [(date(2027, 10, 4), date(2027, 10, 2))]


def test_terminy_zus_czytaja_rejestr_zlozen_raz(tmp_path, conn, kontekst, monkeypatch):
    """Pięć umów z kodem tytułu: rejestr złożeń czyta się raz na całą listę, a nie raz na każdą umówę.
    Lista terminów ma pięć pozycji, jak przed zmianą. Przed zmianą było pięć odczytów."""
    cfg = _cfg(tmp_path)
    _dane_osoby(cfg, conn, kontekst)
    for miesiac in range(1, 6):
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst,
            imie="Anna",
            nazwisko="Testowa",
            pesel=PESEL_PRACOWNIK,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst=f"2027-{miesiac:02d}-04",
            obowiazuje_do_tekst=f"2027-{miesiac:02d}-28",
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
        )
    odczyty: list[None] = []
    oryginalna = uslugi_zlozenia.lista

    def liczona(*args, **kwargs):
        odczyty.append(None)
        return oryginalna(*args, **kwargs)

    monkeypatch.setattr(uslugi_zlozenia, "lista", liczona)
    terminy = uslugi_zus.terminy_zgloszen_zus(cfg, conn)

    assert len(odczyty) == 1
    assert len(terminy) == 5


def test_zlozony_plik_zua_zdejmuje_pozycje(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()
    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4),
    )
    assert _zua_umowy(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 4)), umowa_id)

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-05", sha256_pliku=wynik.sha256
    )

    assert _zua_umowy(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 5)), umowa_id) == []


def test_zlecenie_w_zbiegu_pokazuje_zza_i_znika_po_zlozeniu_zza(tmp_path, conn, kontekst):
    """Zlecenie w zbiegu z etatem niesie tylko składkę zdrowotną, więc ZUA dla niego odmawia i zgłasza się ZZA.
    Terminarz i skrzynka pokazują ZZA, a nie ZUA. Pozycja znika po odnotowaniu złożonego pliku ZZA. Bez poprawki
    pokazywała ZUA i nie znikała po ZZA."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_w_zbiegu(cfg, conn, kontekst)
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 5))
    zza = _zza_umowy(terminy, umowa_id)
    assert [t.data for t in zza] == [date(2027, 1, 11)]
    assert f"python -m eliczydlo zus zgloszenie --rodzaj ZZA --umowa {umowa_id}" in zza[0].opis
    assert _zua_umowy(terminy, umowa_id) == []

    wynik = uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZZA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 5),
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZZA", zlozono="2027-01-06", sha256_pliku=wynik.sha256
    )

    assert _zza_umowy(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 6)), umowa_id) == []


def test_zlozenie_innego_pliku_nie_zdejmuje_pozycji(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")
    conn.execute(SQL_DANE_OSOBY)
    conn.commit()
    uslugi_zus.zgloszenie_zus(
        cfg, conn, kontekst=kontekst, rodzaj="ZUA", umowa_id=umowa_id, kod_przyczyny="", dzis=date(2027, 1, 4),
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2027-01-05",
        sha256_pliku=hashlib.sha256(b"inny plik").hexdigest(),
    )

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 5))

    assert [t.data for t in _zua_umowy(terminy, umowa_id)] == [date(2027, 1, 11)]


def test_likwidacja_jdg_pokazuje_zwua_wlasciciela_do_7_pazdziernika(tmp_path, conn):
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))

    zwua = _zwua(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 9, 30)))

    assert [(t.data, t.data_ustawowa) for t in zwua] == [(date(2027, 10, 7), date(2027, 10, 7))]
    assert "zus wyrejestrowanie --przyczyna" in zwua[0].opis


def test_zwua_bez_daty_w_kartotece_bierze_koniec_z_configu(tmp_path, conn):
    """Okres właściciela nie ma daty końca, a `data_zakonczenia` z configu mówi, kiedy działalność się skończyła:
    wyrejestrowanie idzie z dnia następnego po tym dniu (1.10.2027), termin z art. 36 ust. 11 to 7.10.2027."""
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))

    wynik = uslugi_zus.wyrejestrowanie_zwua(
        cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 9, 30)
    )

    assert wynik.data == date(2027, 10, 1)
    assert wynik.termin == date(2027, 10, 7)
    assert wynik.sciezka.name == "ZWUA-wlasciciel-2027-10-01-051000.xml"


def test_koniec_w_kartotece_rozny_od_configu_odmawia_bez_pliku(tmp_path, conn):
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30), okres_do=date(2027, 9, 29))

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.wyrejestrowanie_zwua(cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 9, 30))

    assert odmowa.value.kod == "zus.zgloszenie_dane"
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_zlozony_zwua_zdejmuje_pozycje_likwidacji(tmp_path, conn, kontekst):
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))
    wynik = uslugi_zus.wyrejestrowanie_zwua(
        cfg, conn, umowa_id=None, kod_przyczyny="100", dzis=date(2027, 9, 30)
    )
    assert _zwua(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 9, 30)))

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZWUA", zlozono="2027-10-02", sha256_pliku=wynik.sha256
    )

    assert _zwua(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 10, 2))) == []


@pytest.mark.parametrize("forma", ["sp_zoo", "jdg"])
def test_termin_zua_z_umowy_wiedzie_do_osoby_i_umowy_a_nie_do_podatkow(tmp_path, conn, kontekst, forma):
    """„Przejdź” przy ZUA z umowy prowadzi do „Osoby i umowy” w obu formach: zgłoszenie składa się z kartoteki."""
    cfg = _cfg(tmp_path, forma=forma)
    umowa_id = _umowa(cfg, conn, kontekst, "2027-01-04")

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 4)).pozycje
    zua = [p for p in pozycje if p.tytul.startswith(f"ZUS ZUA, umowa nr {umowa_id} ")]

    assert zua and all(p.cel_nawigacji == "Osoby i umowy" for p in zua)
    assert zua[0].naprawa == "Sprawdź termin w panelu Zgłoszenia ZUS na ekranie Osoby i umowy."


def test_termin_zwua_wlasciciela_wiedzie_do_osoby_i_umowy(tmp_path, conn):
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 9, 30)).pozycje
    zwua = [p for p in pozycje if p.tytul.startswith("ZUS ZWUA")]

    assert zwua and all(p.cel_nawigacji == "Osoby i umowy" for p in zwua)


def test_zaleglosci_z_miesiaca_konca_dzialalnosci_pokazuje_skrzynka(tmp_path, conn, kontekst):
    """Koniec działalności 30.09.2027. Zaległości za ten miesiąc mają okres `2027-09` (RRRR-MM), więc Skrzynka je
    pokazuje. Z pełną datą `"2027-09-28" > "2027-09"` odrzucała je jako po końcu podmiotu. ZUA z umowy od 28.09.2027: termin
    5.10.2027 (wtorek). ZWUA: 30.09 + 7 dni = 7.10.2027 (czwartek). Dzień kontroli: 8.10.2027."""
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))
    umowa_id = _umowa(cfg, conn, kontekst, "2027-09-28")
    assert date(2027, 10, 5).weekday() == 1 and date(2027, 10, 7).weekday() == 3

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 10, 8)).pozycje

    zua = [p for p in pozycje if p.tytul == f"Po terminie: ZUS ZUA, umowa nr {umowa_id} za 2027-09"]
    zwua = [p for p in pozycje if p.tytul == "Po terminie: ZUS ZWUA właściciela za 2027-09"]
    assert [p.termin for p in zua] == [date(2027, 10, 5)]
    assert [p.termin for p in zwua] == [date(2027, 10, 7)]


def test_przejdz_dla_zaleglosci_zus_wiedzie_do_osoby_i_umowy(tmp_path, conn, kontekst):
    """„Przejdź” przy zaległości ZUA z umowy i ZWUA właściciela prowadzi do „Osoby i umowy”, jak przy terminie.
    Zaległość DRA zostaje przy podatkach."""
    cfg = _jdg_z_okresem(tmp_path, conn, koniec=date(2027, 9, 30))
    umowa_id = _umowa(cfg, conn, kontekst, "2027-09-28")
    tytuly = {f"Po terminie: ZUS ZUA, umowa nr {umowa_id} za 2027-09", "Po terminie: ZUS ZWUA właściciela za 2027-09"}

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 10, 8)).pozycje

    zalegle = [p for p in pozycje if p.tytul in tytuly]
    assert {p.tytul for p in zalegle} == tytuly
    assert all(p.cel_nawigacji == "Osoby i umowy" for p in zalegle)


def _powolanie(cfg, conn, kontekst, obowiazuje_od: str) -> int:
    """Powołanie z wynagrodzeniem: sam zakres zdrowotny (art. 66 ust. 1 pkt 35a ustawy o świadczeniach), kod 225000."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Zbigniew",
        nazwisko="Zarzadowy",
        pesel=PESEL_ZARZAD,
        rodzaj="powolanie",
        obowiazuje_od_tekst=obowiazuje_od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="225000",
        kup="podstawowe",
        zarzad_inny_platnik=False,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
    )


def test_powolanie_z_wynagrodzeniem_ma_zza_zamiast_zua(tmp_path, conn, kontekst):
    """Powołanie z wynagrodzeniem niesie tylko zdrowotne, więc obowiązkiem jest ZZA, a nie ZUA. Umowa od 4.01.2027:
    4.01 + 7 dni = 11.01.2027 (poniedziałek). Bez złożenia zaległość nosi nazwę ZZA i nie ma pozycji ZUA. Plik ZZA
    wytworzony przez program i odnotowany jako złożony zdejmuje ją."""
    cfg = _cfg(tmp_path)
    umowa_id = _powolanie(cfg, conn, kontekst, "2027-01-04")
    _dane_osoby(cfg, conn, kontekst, pesel=PESEL_ZARZAD)

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 4))
    assert [t.data for t in terminy if t.opis.startswith(f"ZUS ZZA, umowa nr {umowa_id} ")] == [date(2027, 1, 11)]

    def zalegle_umowy():
        return [
            (p.obowiazek, p.czego_brak, p.termin)
            for p in uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 12)).pozycje
            if p.obowiazek.endswith(f"umowa nr {umowa_id}")
        ]

    assert zalegle_umowy() == [(f"ZUS ZZA, umowa nr {umowa_id}", "złożenie", date(2027, 1, 11))]

    wynik = uslugi_zus.zgloszenie_do_ubezpieczen(cfg, conn, rodzaj="ZZA", umowa_id=umowa_id, dzis=date(2027, 1, 4))
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZZA", zlozono="2027-01-12", sha256_pliku=wynik.sha256
    )

    assert zalegle_umowy() == []


def test_umowa_sprzed_rozpoczecia_dzialalnosci_nie_ma_zaleglosci(tmp_path, conn, kontekst):
    """Umowa z 4.03.2019 zgłoszona w Płatniku jest sprzed `[dzialalnosc] data_rozpoczecia`, czyli daty rozpoczęcia działalności (1.01.2026): program jej nie
    pilnuje, więc nie ma zaległości ZUA, mimo że plik nigdy nie był w rejestrze złożeń."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2019-03-04")

    zalegle = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 6, 1)).pozycje

    assert [p for p in zalegle if p.obowiazek == f"ZUS ZUA, umowa nr {umowa_id}"] == []


def test_zgloszenie_zlozone_poza_programem_zdejmuje_zaleglosc(tmp_path, conn, kontekst):
    """Umowa od 5.01.2026 (po dacie rozpoczęcia działalności) zgłoszona w Płatniku: program nie ma pliku, więc odnotowanie idzie bez
    pliku, z identyfikatorem `umowa-<id>-2026-01-05-011000`. Termin 5.01 + 7 dni = 12.01.2026 (poniedziałek). Przed wpisem zaległość jest,
    po wpisie znika."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, "2026-01-05")
    dzisiaj = date(2026, 1, 13)

    def zalegle_umowy():
        return [
            p
            for p in uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj).pozycje
            if p.obowiazek == f"ZUS ZUA, umowa nr {umowa_id}"
        ]

    assert [p.termin for p in zalegle_umowy()] == [date(2026, 1, 12)]

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="ZUA", zlozono="2026-01-12",
        identyfikator=f"umowa-{umowa_id}-2026-01-05-011000"
    )

    assert zalegle_umowy() == []
