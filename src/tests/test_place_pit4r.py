"""PIT-4R(13): roczna deklaracja płatnika z zatwierdzonych list płac (E4b).

Liczby oczekiwane policzone ręcznie z przepisu, nie z kodu usługi. Źródło: ustawa o PIT
t.j. Dz.U. 2026 poz. 592 (plik w schowku `/var/tmp/eli-cache/DU-2026-592.pdf`):
- art. 42 ust. 1a: roczna deklaracja do końca stycznia roku następującego po roku podatkowym;
- art. 42 ust. 1: zaliczki przekazywane do 20. dnia następnego miesiąca;
- art. 41 ust. 1: zlecenie, zaliczka od przychodu pomniejszonego o KUP z art. 22 ust. 9
  i składki z art. 26 ust. 1 pkt 2 lit. b, według najniższej stawki 12% (bez kwoty zmniejszającej);
- art. 22 ust. 9 pkt 4: KUP 20% dla przychodów z art. 13 pkt 2, 4–6 i 8 (pkt 8 to zlecenie);
- art. 32 ust. 2 pkt 1: 12% dochodu za miesiąc, w którym dochód od płatnika nie przekroczył 120 000 zł;
- art. 22 ust. 2 pkt 1: KUP 250 zł miesięcznie (pracownik, "podstawowe" jak w E2a);
- art. 27 ust. 1: kwota zmniejszająca podatek 3600 zł rocznie, czyli 300 zł miesięcznie (w zaliczce pracownika jak w E2a);
- art. 63 § 1 Ordynacji podatkowej (t.j. Dz.U. 2026 poz. 622): zaokrąglenie kwot do złotego.

Każde oczekiwane pole poniżej wylicza się ręcznie z tych przepisów; wynik E2a (zaliczka 291 zł) jest
kontraktem wejściowym i nie jest tu liczony od nowa.

Dane fikcyjne: PESEL-e z poprawną sumą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.podatki import pit4r, rejestr_regul
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna
PESEL_ZARZAD = "78030500007"  # 1978-03-05, kobieta (członek zarządu z wynagrodzeniem)
NS = "{http://crd.gov.pl/wzor/2023/11/07/12978/}"
# Dzieci `OsobaFizyczna` (TIdentyfikatorOsobyFizycznej2) są w przestrzeni typów wspólnych.
ETD = "{http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/}"
XSD_DIR: Path = SCHEMATY_XSD_DOMYSLNE
# Odpowiedź „wpłacono w terminie” za każdy miesiąc. Tam, gdzie test nie bada terminowości, odpowiedź zastępuje wpłaty PIT-4; miesiące bez podatku są ignorowane.
TERMINOWO_WSZYSTKIE = ",".join(f"{miesiac:02d}:tak" for miesiac in range(1, 13))


def _cfg(tmp_path, *, forma: str = "sp_zoo") -> Konfiguracja:
    """Spółka (`sp_zoo`) albo JDG z pracownikami (`jdg`, dane osoby z `[podatnik]`)."""
    dane: dict[str, object] = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": forma},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "jpk": {"kod_urzedu_skarbowego": "1472"},
    }
    if forma == "jdg":
        dane["podatnik"] = {
            "imie": "Anna",
            "nazwisko": "Testowa",
            "data_urodzenia": date(1980, 5, 5),
        }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", **kw) -> int:
    domyslne = {
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
        "powolanie": {"kod_tytulu": "225000", "kup": "podstawowe", "wymiar_etatu": None},
    }[rodzaj]
    argumenty = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": pesel,
        "rodzaj": rodzaj,
        "obowiazuje_od_tekst": "2026-01-01",
        "obowiazuje_do_tekst": None,
        "wynagradzany": True,
        "kod_tytulu": domyslne["kod_tytulu"],
        "kup": domyslne["kup"],
        "zarzad_inny_platnik": None if rodzaj != "powolanie" else False,
        "pit2": rodzaj == "umowa_o_prace",
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "wymiar_etatu": domyslne["wymiar_etatu"],
    }
    argumenty.update(kw)
    return uslugi_place.zapisz_umowe_placowa(cfg, conn, kontekst=kontekst, **argumenty)


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, kontekst, *, miesiac: str, data_wyplaty: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _rok_2026(
    tmp_path,
    conn,
    kontekst,
    *,
    z_zleceniem: bool,
    forma: str = "sp_zoo",
    kraj_zleceniobiorcy: str | None = None,
) -> Konfiguracja:
    """Lista za październik (wypłata 10.11.2026) i za listopad (wypłata 10.12.2026).

    Pracownik 6000 zł z PIT-2 w obu listach: zaliczka 291 zł. Zleceniobiorca 3000 zł
    (bez PIT-2) tylko na liście grudniowej."""
    cfg = _cfg(tmp_path, forma=forma)
    umowa_pracownika = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_xi = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_xi, umowa_id=umowa_pracownika, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_xi)

    lista_xii = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_xii, umowa_id=umowa_pracownika, brutto_tekst="6000,00"
    )
    if z_zleceniem:
        umowa_zlecenia = _umowa(
            cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", pit2=False,
            naleznosc_umowy_tekst="3000,00",
        )
        if kraj_zleceniobiorcy is not None:
            # Rezydencja przed pozycją: zaliczka liczy się w dniu dodania pozycji, więc tak jak w programie.
            osoba = conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_zlecenia,)).fetchone()
            uslugi_rezydencja.ustaw(
                cfg,
                conn,
                kontekst=kontekst,
                odbiorca="Anna Testowa",
                osoba="fizyczna",
                kraj=kraj_zleceniobiorcy,
                ubezpieczony_id=int(osoba[0]),
            )
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_xii, umowa_id=umowa_zlecenia, brutto_tekst="3000,00", godziny_tekst="90"
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_xii)
    return cfg


def _pola(xml: bytes) -> dict[str, str]:
    """Pola `PozycjeSzczegolowe` jako słownik nazwa -> tekst."""
    root = etree.fromstring(xml)
    szczegoly = root.find(f"{NS}PozycjeSzczegolowe")
    assert szczegoly is not None
    return {el.tag.removeprefix(NS): el.text or "" for el in szczegoly}


# --- pełny przypływ: liczby z przepisu ---------------------------------------


def test_dwa_miesiace_pracownika_daja_582_w_wierszu_stosunku_pracy(tmp_path, conn, kontekst):
    # Pracownik 6000 zł, PIT-2 -> zaliczka 291 w każdym miesiącu (wynik E2a, test_place_lista).
    # Ręcznie: 6000 − 585,60 (9,76%) − 90 (1,5%) − 147 (2,45%) − 250 KUP = 4927,40 → 4927;
    # 12% = 591,24; − 300 kwota zmniejszająca = 291,24 → 291 (art. 63 OP).
    # XI (P_32) i XII (P_33) to 291 + 291. P_80/P_81 to suma pobranych zaliczek (wiersz 5) za XI i XII.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE)
    pola = _pola(xml)
    assert pola["P_32"] == "291"
    assert pola["P_33"] == "291"
    assert int(pola["P_32"]) + int(pola["P_33"]) == 582
    assert pola["P_80"] == "291" and pola["P_81"] == "291"
    # Liczba podatników z umową o pracę: 1 w XI (P_26) i w XII (P_27).
    assert pola["P_26"] == "1" and pola["P_27"] == "1"
    # Wiersz 11 za XII: 0,3 % z 291 zł = 0,873 zł, zaokrąglone do 1 zł (art. 63 § 1 OP).
    # Wiersz 12 = wiersz 10 minus wiersz 11; część E (grosze) to ten sam wiersz 12, nie suma zaliczek.
    assert pola["P_145"] == "1"
    assert pola["P_157"] == "290" and pola["P_182"] == "290.00"
    # Styczeń bez listy: zero w wierszu 12 (wymagane przez schemat każdego miesiąca).
    assert pola["P_146"] == "0"
    assert pola["P_158"] == "2"


def test_zlecenie_nierezydenta_nie_idzie_do_pit4r(tmp_path, conn, kontekst):
    # Zleceniobiorca z DE: 3000 zł idzie ryczałtem 20 % bez KUP i bez składek, czyli 3000 × 20 % = 600 zł
    # (art. 29 ust. 1 pkt 1 PIT). Ten podatek wykazuje IFT, a nie PIT-4R (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT).
    # W PIT-4R za XII zostaje tylko zaliczka pracownika: 291 zł (jak w teście bez zlecenia), a wiersz 3 to 0.
    # Do wpłaty 290 zł, bo 0,3 % wynagrodzenia płatnika z 291 zł to po zaokrągleniu 1 zł.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True, kraj_zleceniobiorcy="DE")
    zaliczka, podstawa = conn.execute(
        "SELECT p.zaliczka, p.podstawa_zaliczki FROM pozycja_listy_plac p "
        "JOIN umowa_placowa u ON u.id = p.umowa_placowa_id WHERE u.rodzaj = 'umowa_zlecenia'"
    ).fetchone()
    assert (str(zaliczka), podstawa) == ("600", "ryczalt_20")

    xml, _wydruk = uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE)
    pola = _pola(xml)
    assert pola["P_57"] == "0"
    assert pola["P_81"] == "291"
    assert pola["P_157"] == "290" and pola["P_182"] == "290.00"


def test_zleceniobiorca_w_grudniu_dodaje_sie_do_sumy_wierszy(tmp_path, conn, kontekst):
    # Zlecenie 3000 zł: emerytalna 9,76% = 292,80 + rentowa 1,5% = 45,00 (art. 26 ust. 1 pkt 2 lit. b),
    # chorobowa 0 (dobrowolne_chorobowe=False). Razem składki 337,80. KUP 20% z (3000 − 337,80) = 532,44
    # (art. 22 ust. 9 pkt 4, art. 13 pkt 8). Podstawa 3000 − 337,80 − 532,44 = 2129,76 → 2130 (art. 63 OP).
    # Zaliczka 12% × 2130 = 255,60 → 256 (art. 41 ust. 1: bez kwoty zmniejszającej). Suma XII = 291 + 256 = 547.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE)
    pola = _pola(xml)
    assert pola["P_57"] == "256"  # wiersz 3 (art. 41), XII
    assert pola["P_33"] == "291"  # wiersz 1 (art. 32), XII
    assert pola["P_81"] == "547"  # suma wierszy 1–4, XII
    # 547 zł × 0,003 = 1,641 zł → 2 zł; wiersz 12 = 547 − 2.
    assert pola["P_145"] == "2"
    assert pola["P_157"] == "545" and pola["P_182"] == "545.00"
    assert pola["P_32"] == "291"  # XI bez zlecenia


def test_jdg_z_pracownikiem_podpisuje_sie_osoba_fizyczna(tmp_path, conn, kontekst):
    # JDG: płatnik to osoba fizyczna, więc w Podmiot1 idzie OsobaFizyczna z danymi z [podatnik].
    # Zaliczka 291 jak u spółki: ta sama usługa, inny wariant podmiotu.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False, forma="jdg")
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    root = etree.fromstring(xml)
    osoba = root.find(f"{NS}Podmiot1/{NS}OsobaFizyczna")
    assert osoba is not None
    assert osoba.find(f"{ETD}NIP").text == NIP_TESTOWY
    assert osoba.find(f"{ETD}ImiePierwsze").text == "Anna"
    assert osoba.find(f"{ETD}DataUrodzenia").text == "1980-05-05"
    assert root.find(f"{NS}Podmiot1/{NS}OsobaNiefizyczna") is None
    assert _pola(xml)["P_32"] == "291"


def test_zarzad_w_grudniowej_liscie_wchodzi_do_wiersza_art_41(tmp_path, conn, kontekst):
    # Członek zarządu 5000 zł bez PIT-2: KUP 250, podstawa 4750, zaliczka 12% = 570 (art. 41 ust. 1
    # ustawy o PIT, Dz.U. 2026 poz. 592; KUP z art. 22 ust. 9 pkt 5). Art. 13 pkt 7 jest w wierszu 3
    # formularza (P_46–P_57, „art. 41 ustawy”), więc grudzień to 570 w P_57, w sumie P_81 i w wierszu 12.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", pit2=False, naleznosc_nieokreslona=True,
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="5000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    pola = _pola(xml)
    assert pola["P_57"] == "570"
    assert pola["P_81"] == "570"
    # 570 zł × 0,003 = 1,71 zł → 2 zł; wiersz 12 = 570 − 2.
    assert pola["P_145"] == "2"
    assert pola["P_157"] == "568"


def test_odmowa_za_rok_niezakonczony_nawet_z_zatwierdzonymi_listami(tmp_path, conn, kontekst):
    # Art. 42 ust. 1a: roczna deklaracja składana jest za zakończony rok. Listy za 2026 są zatwierdzone,
    # ale 9.12 i 31.12.2026 rok jeszcze trwa: odmowa, bez pliku.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True)
    for dzisiaj in (date(2026, 12, 9), date(2026, 12, 31)):
        with pytest.raises(NieprawidloweDaneError, match="się nie skończył"):
            uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=dzisiaj)


def test_odmowa_za_rok_niezakonczony_przed_sprawdzeniem_list(tmp_path, conn, kontekst):
    # Brak list i rok trwa: pierwsza odmowa to powód z roku, a nie „brak zatwierdzonych list”.
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="się nie skończył"):
        uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2026, 12, 9))


def test_pit4r_za_zakonczony_rok_powstaje_1_stycznia(tmp_path, conn, kontekst):
    # 1 stycznia następnego roku rok jest zakończony: ta sama lista daje ten sam wiersz (291 w P_33).
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 1), terminowosc=TERMINOWO_WSZYSTKIE
    )
    assert _pola(xml)["P_33"] == "291"


def test_xml_przechodzi_xsd_i_nosi_podmiot_spolki(tmp_path, conn, kontekst):
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    root = etree.fromstring(xml)
    assert root.find(f"{NS}Naglowek/{NS}KodFormularza").text == "PIT-4R"
    assert root.find(f"{NS}Naglowek/{NS}KodUrzedu").text == "1472"
    assert root.find(f"{NS}Naglowek/{NS}Rok").text == "2026"
    osoba = root.find(f"{NS}Podmiot1/{NS}OsobaNiefizyczna")
    assert osoba is not None
    assert osoba.find(f"{NS}NIP").text == NIP_TESTOWY
    assert osoba.find(f"{NS}PelnaNazwa").text == "Testowa Spółka"
    # Pouczenia: schemat przyjmuje tylko 1 (akceptacja przez składającego).
    assert root.find(f"{NS}Pouczenia").text == "1"


# --- odmowy: zero pliku, zero danych ------------------------------------------


def test_odmowa_gdy_lista_za_rok_jest_robocza(tmp_path, conn, kontekst):
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    _lista(cfg, conn, kontekst, miesiac="2026-12", data_wyplaty="2026-12-28", numer="12/2026")
    with pytest.raises(NieprawidloweDaneError, match="jest robocza"):
        uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15))


def test_odmowa_bez_zatwierdzonych_list_za_rok(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="Brak zatwierdzonych list"):
        uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15))


def test_odmowa_bez_kodu_urzedu_w_configu(tmp_path, conn, kontekst):
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    bez_kodu = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={**cfg.dane_surowe, "jpk": {"kod_urzedu_skarbowego": ""}},
    )
    with pytest.raises(KonfiguracjaError, match="kod_urzedu_skarbowego"):
        uslugi_place.zbuduj_pit4r(
            bez_kodu, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
        )


# --- XSD: walidacja jest prawdziwa, nie tylko wywołana -----------------------


def test_xsd_odrzuca_kod_urzedu_spoza_slownika():
    miesiace = [pit4r.MiesiacPit4R(0, 0, 0, 0)] * 12
    with pytest.raises(PodatkiError, match="KodUrzedu"):
        pit4r.buduj_xml(
            rok=2026,
            platnik=pit4r.PlatnikNiefizyczny(nip=NIP_TESTOWY, pelna_nazwa="Testowa Spółka"),
            kod_urzedu="9999",
            miesiace=miesiace,
            katalog_xsd=XSD_DIR,
        )


def test_xsd_przyjmuje_osobe_fizyczna_jdg_w_podmiot1():
    miesiace = [pit4r.MiesiacPit4R(1, 291, 0, 1)] * 12
    xml = pit4r.buduj_xml(
        rok=2026,
        platnik=pit4r.PlatnikFizyczny(
            nip=NIP_TESTOWY, imie="Anna", nazwisko="Testowa", data_urodzenia=date(1980, 5, 5)
        ),
        kod_urzedu="1472",
        miesiace=miesiace,
        katalog_xsd=XSD_DIR,
    )
    root = etree.fromstring(xml)
    osoba = root.find(f"{NS}Podmiot1/{NS}OsobaFizyczna")
    assert osoba is not None
    assert osoba.find(f"{ETD}DataUrodzenia").text == "1980-05-05"
    assert root.find(f"{NS}Podmiot1/{NS}OsobaNiefizyczna") is None


def test_wiersze_wymagaja_dwunastu_miesiecy():
    with pytest.raises(PodatkiError, match="12 miesięcy"):
        pit4r.wiersze_formularza([pit4r.MiesiacPit4R(0, 0, 0, 0)] * 11)


# --- rejestr złożeń: skrót z pliku, nie od człowieka --------------------------


def test_odnotowanie_zapisuje_pit4r_z_sha256_pliku(tmp_path, conn, kontekst):
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    plik = tmp_path / "PIT-4R-2026.xml"
    plik.write_bytes(xml)
    id_wpisu = uslugi_place.odnotuj_pit4r(
        conn, kontekst=kontekst, rok=2026, plik=plik, zlozono="2027-01-29 10:00"
    )
    rodzaj, okres, sha = conn.execute(
        "SELECT rodzaj, okres, sha256_pliku FROM zlozenie WHERE id = ?", (id_wpisu,)
    ).fetchone()
    assert rodzaj == "PIT-4R"
    assert okres == "2026"
    assert sha == hashlib.sha256(xml).hexdigest()


def test_odnotowanie_z_bajtow_liczy_sha256_z_tych_samych_bajtow(tmp_path, conn, kontekst):
    # Łącze: bajty z laptopa. Wykonawca zapisuje je w biezace/<rok>/pit4r/ i liczy SHA-256
    # z tych bajtów (nie od człowieka); nazwa pliku ma 12 znaków skrótu.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=True)
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    id_wpisu = polecenia.odnotuj_pit4r_z_bajtow(
        cfg,
        conn,
        kontekst=kontekst,
        rok=2026,
        nazwa="C:\\Dokumenty\\PIT-4R-2026.xml",
        zawartosc=xml,
        zlozono="2027-01-29 10:00",
    )
    sha, = conn.execute("SELECT sha256_pliku FROM zlozenie WHERE id = ?", (id_wpisu,)).fetchone()
    assert sha == hashlib.sha256(xml).hexdigest()
    zapisany = cfg.sciezka("biezace") / "2026" / "pit4r" / f"{sha[:12]}-PIT-4R-2026.xml"
    assert zapisany.read_bytes() == xml


def test_odnotowanie_z_bajtow_odmawia_nie_xml(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(ValueError, match="oczekiwany jest plik .xml"):
        polecenia.odnotuj_pit4r_z_bajtow(
            cfg, conn, kontekst=kontekst, rok=2026, nazwa="pit.pdf", zawartosc=b"%PDF", zlozono="2027-01-29 10:00"
        )


def test_odnotowanie_bez_pliku_to_odmowa(tmp_path, conn, kontekst):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_place.odnotuj_pit4r(
            conn, kontekst=kontekst, rok=2026, plik=tmp_path / "brak.xml", zlozono="2027-01-29 10:00"
        )
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


# --- termin: 31 stycznia przesunięty na dzień roboczy ------------------------


def test_termin_pit4r_za_2026_wypada_1_lutego_2027(tmp_path, conn, kontekst):
    # 31.01.2027 to niedziela: art. 12 § 5 OP przesuwa na poniedziałek 1.02.2027.
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 9))
    pit4r_terminy = [t for t in terminy if t.opis.startswith("PIT-4R za 2026")]
    assert len(pit4r_terminy) == 1
    assert pit4r_terminy[0].data == date(2027, 2, 1)
    assert pit4r_terminy[0].data_ustawowa == date(2027, 1, 31)


def test_termin_pit4r_nie_istnieje_bez_zatwierdzonej_listy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    assert terminarz_model.pit4r_roczny([]) == []
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 9))
    assert not [t for t in terminy if "PIT-4R" in t.opis]


# --- wynagrodzenie płatnika (art. 28 § 1 Ordynacji podatkowej, wiersz 11) -----------------------

def test_stawka_wynagrodzenia_platnika_0_3_procent_od_2024_a_przed_odmowa():
    # Dz.U. 2022 poz. 1377 § 1 pkt 1: 0,3 % kwoty podatków pobranych. Okres 1.07.2022-31.12.2023
    # ma stawkę 0,6 % z § 3 dla PIT od dochodu ze skali, więc program tego okresu nie liczy.
    assert rejestr_regul.wartosc(
        rejestr_regul.PIT_WYNAGRODZENIE_PLATNIKA_STAWKA, date(2026, 12, 31)
    ) == Decimal("0.003")
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.PIT_WYNAGRODZENIE_PLATNIKA_STAWKA, date(2023, 12, 31))
    assert blad.value.kod == "podatki.brak_reguly"


def test_wynagrodzenie_platnika_zaokragla_do_zlotego_jak_art_63():
    # Art. 63 § 1 OP: końcówki poniżej 50 groszy pomija się, 50 groszy i więcej podwyższa się.
    # 150 zł × 0,003 = 0,45 zł → 0 zł; 167 zł × 0,003 = 0,501 zł → 1 zł; 291 zł × 0,003 = 0,873 zł → 1 zł.
    stawka = Decimal("0.003")
    assert uslugi_place._wynagrodzenie_platnika(150, stawka) == 0
    assert uslugi_place._wynagrodzenie_platnika(167, stawka) == 1
    assert uslugi_place._wynagrodzenie_platnika(291, stawka) == 1


def test_wiersz_12_to_wiersz_10_minus_wiersz_11_za_kazdy_miesiac():
    # Adnotacja schematu PIT-4R przy P_146: od kwot wiersza 10 odejmuje się kwoty wiersza 11.
    miesiace = [pit4r.MiesiacPit4R(1, 300, 0, 4)] * 12
    pola = pit4r.wiersze_formularza(miesiace)
    assert pola[122] == "300"  # wiersz 10, I
    assert pola[134] == "4"  # wiersz 11, I
    assert pola[146] == "296"  # wiersz 12, I = 300 − 4
    assert pola[157] == "296"  # wiersz 12, XII
    assert pola[182] == "296.00"  # część E = wiersz 12 w grudniu: 300 − 4 (C075#1)



def test_po_zlozeniu_pit4r_ten_sam_plik_przechodzi_a_zmieniona_lista_odmawia(tmp_path, conn, kontekst):
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    pierwszy = uslugi_place.zapisz_pit4r(
        cfg, conn, kontekst=kontekst, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    uslugi_place.odnotuj_pit4r(conn, kontekst=kontekst, rok=2026, plik=pierwszy.sciezka, zlozono="2027-01-29 10:00")
    powtorny = uslugi_place.zapisz_pit4r(
        cfg, conn, kontekst=kontekst, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    assert powtorny.sha256 == pierwszy.sha256
    # Nowa lista za wrzesień (wypłata 10.10.2026) dokłada zaliczkę do roku, więc zbudowany teraz plik ma inne kwoty.
    umowa_pracownika = conn.execute("SELECT MIN(id) FROM umowa_placowa").fetchone()[0]
    lista_ix = _lista(cfg, conn, kontekst, miesiac="2026-09", data_wyplaty="2026-10-10", numer="9/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_ix, umowa_id=umowa_pracownika, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_ix)
    _xml, wydruk_nowy = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_place.zapisz_pit4r(
            cfg, conn, kontekst=kontekst, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO_WSZYSTKIE
        )
    assert blad.value.kod == "podatki.zeznanie_zlozone"
    assert wydruk_nowy in str(blad.value)
    assert sorted(p.name for p in (cfg.sciezka("biezace") / "2026" / "pit4r").glob("*.xml")) == [pierwszy.sciezka.name]


def test_pit4r_nie_potraca_wynagrodzenia_za_miesiac_zaplaconego_po_terminie(tmp_path, conn, kontekst):
    """Listy: za październik (wypłata 10.11.2026) i za listopad (wypłata 10.12.2026), po 291 zł podatku każda.
    PIT-4R wykazuje miesiąc wypłaty, więc podatek z wypłaty 10.11 to listopad (wpłata PIT-4 okres 2026-11, termin 20.12.2026,
    niedziela, więc 21.12.2026). Wpłacono go 18.12.2026 w kwocie 290 zł, czyli w terminie: wynagrodzenie płatnika
    291 × 0,003 = 0,873 zł → 1 zł (art. 63 § 1 Ordynacji podatkowej). Podatek z wypłaty 10.12 to grudzień (okres 2026-12,
    termin 20.01.2027). Wpłacono go 05.02.2027 w całości, po terminie, więc wynagrodzenie za grudzień to 0 zł
    (art. 28 § 1 Ordynacji podatkowej). Przed poprawką program potrąca 1 zł także za grudzień.
    Wiersz 12 grudnia (P_157 i część E, P_182) to podatek 291 zł minus wynagrodzenie 0 zł = 291 zł, a przed poprawką 290 zł."""
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2026, 12, 18), okres="2026-11",
        kwota=Decimal("290"),
    )
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2027, 2, 5), okres="2026-12",
        kwota=Decimal("291"),
    )
    # Grudzień wpłacono po terminie, więc odpowiedź o nim to „nie”; „tak” przy tej wpłacie odmawia.
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc="11:tak,12:nie"
    )
    pola = _pola(xml)
    assert pola["P_144"] == "1"
    assert pola["P_145"] == "0"
    assert pola["P_157"] == "291"
    assert pola["P_182"] == "291.00"


def test_pit4r_odmawia_miesiaca_z_podatkiem_bez_wplaty_i_odpowiedzi(tmp_path, conn, kontekst):
    """Podatek z wypłaty 10.12 (grudzień, 291 zł) nie ma ani wpłaty PIT-4, ani odpowiedzi MM:tak/MM:nie. Program nie wie,
    czy wpłacono w terminie, więc nie zbuduje PIT-4R. Podatek z wypłaty 10.11 wpłacono w terminie (290 zł), więc tylko grudzień jest brakiem."""
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2026, 12, 18), okres="2026-11",
        kwota=Decimal("290"),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15))
    assert blad.value.kod == "place.pit4r_terminowosc"
    assert "Za miesiące 12 (2026 r.) nie ma zapisanej wpłaty PIT-4" in str(blad.value)


def test_pit4r_odpowiedz_nie_zeruje_wynagrodzenia_bez_wplaty(tmp_path, conn, kontekst):
    """Odpowiedź `12:nie` przy braku wpłaty za grudzień daje wynagrodzenie 0 zł. Listopad (wypłata 10.11) ma odpowiedź
    `11:tak` i wpłatę 290 zł w terminie, więc zostaje 1 zł (291 × 0,003 = 0,873 zł → 1 zł)."""
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2026, 12, 18), okres="2026-11",
        kwota=Decimal("290"),
    )
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc="11:tak,12:nie"
    )
    pola = _pola(xml)
    assert pola["P_144"] == "1"
    assert pola["P_145"] == "0"


def test_pit4r_odpowiedz_sprzeczna_z_wplata_odmawia(tmp_path, conn, kontekst):
    """Grudzień wpłacono 05.02.2027, po terminie, więc zapisana wpłata mówi „nie”. Odpowiedź `12:tak` jest sprzeczna,
    program nie wybiera między nimi i odmawia."""
    cfg = _rok_2026(tmp_path, conn, kontekst, z_zleceniem=False)
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2026, 12, 18), okres="2026-11",
        kwota=Decimal("290"),
    )
    podatki_wplaty.zapisz(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4, data_wplaty=date(2027, 2, 5), okres="2026-12",
        kwota=Decimal("291"),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit4r(
            cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc="11:tak,12:tak"
        )
    assert blad.value.kod == "place.pit4r_terminowosc"
    assert "Odpowiedź dla miesiąca 12 mówi „tak”" in str(blad.value)


def test_zaliczka_marzec_wplacona_po_terminie_nie_daje_wynagrodzenia_platnika(conn):
    """Zaliczki za marzec 2026 razem 10000 zł (1000000 gr), wpłacone 30.04.2026. Termin PIT-4 za marzec to 20.04.2026,
    więc wpłata jest po terminie i wynagrodzenie płatnika za marzec to 0. W terminie byłoby 10000 × 0,003 = 30 zł,
    które program potrącał mimo spóźnienia. Sprawdzane na `_wplacono_w_terminie`, bo zbudowanie PIT-4R wymagałoby
    list płac na 10000 zł podatku; wynagrodzenie w PIT-4R bierze się z tej samej decyzji."""
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2026, 4, 30),
        okres="2026-03",
        kwota=Decimal("10000"),
    )
    podatek = [0] * 12
    podatek[2] = 1_000_000
    w_terminie = uslugi_place._wplacono_w_terminie(
        conn,
        2026,
        podatek,
        {},
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        termin_funkcja=terminarz_model.termin_pit4,
        nazwa="PIT-4",
        kod="place.pit4r_terminowosc",
    )
    assert w_terminie[2] is False
