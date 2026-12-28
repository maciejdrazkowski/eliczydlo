"""Usługa i polecenia CLI zeznania PIT-36(32) w XML: zapis pliku, odmowa bez danych
adresowych, nazwa `.nieaktualny` po odmowie, dane wpisane poleceniem `pit36-dane`.

Kwoty oczekiwane policzone ręcznie: dochód 150 000 zł na skali 2026 daje podatek
0,12 × 120 000 + 0,32 × 30 000 − 3 600 = 20 400 zł (art. 27 ust. 1 ustawy o PIT).
"""

from __future__ import annotations

import dataclasses
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.bledy import BazaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import pit36_xml, zeznanie_plik
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow

ROK = 2026
NS_PIT36 = "{http://crd.gov.pl/wzor/2026/10/13/14405/}"


def _config(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir(exist_ok=True)
    plik = tmp_path / "config.toml"
    plik.write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n"
        '[harmonogram]\nsystem = "schtasks"\n\n'
        '[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\ndata_urodzenia = "1990-01-01"\n'
        'email = "test@example.com"\nadres_zamieszkania = "ul. Testowa 1, 00-001 Testowo"\n\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\nbiezace = "biezace"\n\n'
        '[jpk]\nkod_urzedu_skarbowego = "2210"\n',
        encoding="utf-8",
    )
    return plik


def _przygotuj_baze(tmp_path: Path, przychod: str):
    cfg = core_config.wczytaj(sciezka_config=_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    zasiej_zbieg_tytulow(conn)
    zasiej_pit11_bez_wyplat(conn, rok=ROK)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="2210",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac=f"{ROK}-01",
        data_zdarzenia=date(ROK, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura testowa",
        kwota_netto=Decimal(przychod),
        nip_pracodawcow=[],
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0"))
    return cfg, conn


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, conn = _przygotuj_baze(tmp_path, "150000.00")
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg_50k(tmp_path: Path):
    """Ten sam rok co `jdg`, ale przychód 50 000 zł: ulga na jedno dziecko mieści się w progu i w podatku."""
    cfg, conn = _przygotuj_baze(tmp_path, "50000.00")
    yield cfg, conn
    conn.close()


_ADRES = pit36_xml.AdresPolski(
    wojewodztwo="mazowieckie",
    powiat="Testowy",
    gmina="Testowo",
    miejscowosc="Testowo",
    kod_pocztowy="00-001",
    nr_domu="1",
    ulica="Testowa",
)


def test_usluga_zapisuje_plik_przechodzacy_xsd_i_zwraca_podatek(jdg):
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)

    wynik = uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))

    assert wynik.sciezka == cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml"
    assert wynik.podatek_nalezny == Decimal("20400")
    assert wynik.podatek_do_zaplaty == Decimal("20400")
    assert wynik.nadplata == Decimal("0")
    bajty = wynik.sciezka.read_bytes()
    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-36(32)_v3-1E_schemat.xsd").waliduj(bajty).ok
    korzen = etree.fromstring(bajty)
    assert korzen.find(f".//{NS_PIT36}P_306").text == "20400"
    assert not (wynik.sciezka.parent / "2026-pit36.xml.tmp").exists()


def test_zmiana_adresu_nie_kasuje_malzonka_i_zapisuje_stan_przed_i_po(jdg):
    # Małżonek 2026: PESEL 80010100109 (suma kontrolna zgodna), przychód 12000,00 zł, koszty 500,00 zł, zaliczka
    # 1500 zł, składki 1645,20 zł. Formularz otwiera się z zapisanych pól, więc poprawka numeru domu wysyła te same
    # wartości i małżonek zostaje. Adres jest w tabeli zeznania, a dziennik mówi tylko, że się zmienił.
    cfg, conn = jdg
    pesel_malzonka = "80010100109"
    adres = dict(
        wojewodztwo="mazowieckie", powiat="Testowy", gmina="Testowo", miejscowosc="Testowo",
        kod_pocztowy="00-001", ulica="Testowa", nr_lokalu="",
    )
    malzonek = dict(
        malzonek_nip=pesel_malzonka, malzonek_imie="Anna", malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1982-03-04", malzonek_przychod="12000,00", malzonek_koszty="500,00",
        malzonek_zaliczka="1500", malzonek_skladki_spoleczne="1645,20",
    )
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), nr_domu="1", **adres, **malzonek)

    pola = uslugi_podatki.pola_danych_pit36(cfg, conn, 2026)
    assert {k: pola[k] for k in malzonek} == malzonek
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), nr_domu="2", **adres, **pola_malzonka(pola))

    zapisane = uslugi_podatki.pola_danych_pit36(cfg, conn, 2026)
    assert {k: zapisane[k] for k in malzonek} == malzonek
    assert {k: zapisane[k] for k in (*adres, "nr_domu")} == {**adres, "nr_domu": "2"}
    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
        ("dane_pit36_zapisane",),
    ).fetchall()
    assert len(wpisy) == 2
    assert wpisy[0][0] is None
    przed, po = json.loads(wpisy[1][0]), json.loads(wpisy[1][1])
    assert po["adres_zmieniony"] == "tak"
    assert not {*adres, "nr_domu"} & (przed.keys() | po.keys())
    # Dane osób nie idą do dziennika (zasada z `_DANE_OSOB_W_PIT36`): ani PESEL-u, ani imienia, nazwiska, daty urodzenia.
    for dane in (przed, po):
        assert dane["malzonek"] == "jest"
        assert not {"malzonek_nip", "malzonek_imie", "malzonek_nazwisko", "malzonek_data_urodzenia"} & dane.keys()
        assert pesel_malzonka not in json.dumps(dane)
        assert "Anna" not in json.dumps(dane)
        assert "1982-03-04" not in json.dumps(dane)
    assert przed["malzonek_przychod"] == po["malzonek_przychod"] == "12000,00"
    assert "malzonek_zmieniony" not in po


def test_dziennik_po_zapisie_ma_stan_cywilny_i_kwoty_osobno_bez_danych_osob(jdg):
    """Wpis w dzienniku powstaje po obu zapisach (adres, małżonek, rozliczenie) i niesie to, co się zmieniło: stan
    cywilny i kwoty małżonka osobno. Zmiana tylko imienia małżonka daje `malzonek_zmieniony`, a samego imienia
    w wpisie nie ma."""
    cfg, conn = jdg
    adres = dict(
        wojewodztwo="mazowieckie", powiat="Testowy", gmina="Testowo", miejscowosc="Testowo",
        kod_pocztowy="00-001", ulica="Testowa", nr_lokalu="", nr_domu="1",
    )
    malzonek = dict(
        malzonek_nip="80010100109", malzonek_imie="Anna", malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1982-03-04", malzonek_przychod="12000,00", malzonek_koszty="500,00",
        malzonek_zaliczka="1500", malzonek_skladki_spoleczne="1645,20",
    )
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), **adres, **malzonek)
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, 2026, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), **adres, **{**malzonek, "malzonek_imie": "Ewa"},
        stan_cywilny="malzenstwo_caly_rok",
        malzonek_osobno_dochod="1000,00",
        malzonek_osobno_skladki_spoleczne="100,00",
    )

    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
        ("dane_pit36_zapisane",),
    ).fetchall()
    assert len(wpisy) == 2
    przed, po = json.loads(wpisy[1][0]), json.loads(wpisy[1][1])
    assert przed["stan_cywilny"] == ""
    assert po["stan_cywilny"] == "malzenstwo_caly_rok"
    assert "malzonek_osobno_dochod" not in przed
    assert po["malzonek_osobno_dochod"] == "1000,00"
    assert po["malzonek_osobno_skladki_spoleczne"] == "100,00"
    assert "malzonek_zmieniony" not in przed
    assert po["malzonek_zmieniony"] == "tak"
    for dane in (przed, po):
        assert not {"malzonek_nip", "malzonek_imie", "malzonek_nazwisko", "malzonek_data_urodzenia"} & dane.keys()
        for tekst in ("80010100109", "Anna", "Ewa", "1982-03-04"):
            assert tekst not in json.dumps(dane)


def pola_malzonka(pola: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in pola.items() if k.startswith("malzonek_")}


def test_bez_danych_adresowych_odmawia_i_nie_zapisuje_pliku(jdg):
    cfg, conn = jdg

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))

    assert blad.value.kod == "podatki.pit36_brak_danych"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").exists()


def test_wycofany_zapis_nie_zostawia_pliku_pit36(jdg):
    # Plik powstaje dopiero po commicie: przerwany blok transakcji nie zostawia XML na dysku.
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
            raise RuntimeError("przerwanie po zapisie")

    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").exists()


def test_odmowa_po_zapisanym_pliku_zmienia_go_na_nieaktualny(jdg):
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
    uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    conn.execute("DELETE FROM zeznanie_pit36_dane WHERE rok = ?", (ROK,))
    conn.commit()

    with pytest.raises(PodatkiError):
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))

    katalog = cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert not (katalog / "2026-pit36.xml").exists()
    assert (katalog / "2026-pit36.xml.nieaktualny").exists()


def test_polecenie_pit36_dane_ustaw_i_xml(jdg, tmp_path: Path, capsys):
    plik = tmp_path / "config.toml"
    cfg, conn = jdg
    conn.close()

    kod = main(
        [
            "--config", str(plik), "podatki", "pit36-dane", "ustaw", "--rok", "2026",
            "--wojewodztwo", "mazowieckie", "--powiat", "Testowy", "--gmina", "Testowo",
            "--miejscowosc", "Testowo", "--kod-pocztowy", "00-001", "--ulica", "Testowa",
            "--nr-domu", "1",
        ]
    )
    assert kod == 0, capsys.readouterr().out

    kod = main(["--config", str(plik), "podatki", "pit36-xml", "--rok", "2026"])
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Podatek należny (poz. 306): 20400 zł" in wyjscie


_CLI_ADRES = [
    "--wojewodztwo", "mazowieckie", "--powiat", "Testowy", "--gmina", "Testowo",
    "--miejscowosc", "Testowo", "--kod-pocztowy", "00-001", "--ulica", "Testowa", "--nr-domu", "1",
]
_CLI_MALZONEK = [
    "--malzonek-nip", "80010100109", "--malzonek-imie", "Anna", "--malzonek-nazwisko", "Testowa",
    "--malzonek-data-urodzenia", "1980-01-01", "--malzonek-przychod", "12000", "--malzonek-koszty", "500",
    "--malzonek-zaliczka", "1500", "--malzonek-skladki-spoleczne", "1645.20",
    "--malzonek-sposob-zaliczek", "kwartalne",
]


def test_polecenie_pit36_dane_ponowny_zapis_nie_kasuje_malzonka(jdg, tmp_path: Path, capsys):
    """Zapis z jedną flagą (`--miejscowosc`) bierze resztę pól z zapisanego zeznania, więc adres i małżonek zostają.
    Małżonka usuwa dopiero `--usun-malzonka`, a łączenie go z danymi małżonka to odmowa."""
    plik = tmp_path / "config.toml"
    cfg, conn = jdg
    conn.close()
    ustaw = ["--config", str(plik), "podatki", "pit36-dane", "ustaw", "--rok", "2026"]
    pokaz = ["--config", str(plik), "podatki", "pit36-dane", "pokaz", "--rok", "2026"]

    assert main([*ustaw, *_CLI_ADRES, *_CLI_MALZONEK]) == 0, capsys.readouterr().out
    capsys.readouterr()

    assert main([*ustaw, "--miejscowosc", "Radom"]) == 0, capsys.readouterr().out
    capsys.readouterr()
    assert main(pokaz) == 0
    wyjscie = capsys.readouterr().out
    assert "Radom" in wyjscie
    assert "przychód 12000" in wyjscie
    assert "Rozliczenie indywidualne." not in wyjscie

    assert main([*ustaw, "--usun-malzonka", "--malzonek-imie", "Ewa"]) == 1
    assert "BŁĄD" in capsys.readouterr().out

    assert main([*ustaw, "--usun-malzonka"]) == 0, capsys.readouterr().out
    capsys.readouterr()
    assert main(pokaz) == 0
    wyjscie = capsys.readouterr().out
    assert "Rozliczenie indywidualne." in wyjscie
    assert "Radom" in wyjscie


def _malzonek_pit36(*, przychod: str, koszty: str, zaliczka: str = "1000", skladki: str = "0.00") -> pit36_xml.DaneMalzonkaP36:
    return pit36_xml.DaneMalzonkaP36(
        identyfikator="1111111111",
        rodzaj_identyfikatora="nip",
        imie="Anna",
        nazwisko="Testowa",
        data_urodzenia=date(1980, 1, 1),
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        zaliczka_pobrana=Decimal(zaliczka),
        skladki_spoleczne=Decimal(skladki),
    )


def _liczba_zeznan_pit36(conn) -> int:
    return conn.execute("SELECT count(*) FROM zeznanie_pit36_dane").fetchone()[0]


def test_dane_pit36_zly_kod_pocztowy_odmawia_z_nazwa_pola(jdg):
    """Kod wpisany bez myślnika ("00950") to odmowa z komunikatem, a nie `IntegrityError` z tabeli."""
    cfg, conn = jdg
    adres = dataclasses.replace(_ADRES, kod_pocztowy="00950")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=adres, malzonek=None)
    assert blad.value.kod == "podatki.pit36_kod_pocztowy"
    assert "00-000" in str(blad.value)
    assert _liczba_zeznan_pit36(conn) == 0


def test_dane_pit36_koszty_malzonka_ponad_przychod_odmawia(jdg):
    """Koszty 30 000,01 zł przy przychodzie 30 000,00 zł: odmowa przed zapisem, nie CHECK w tabeli."""
    cfg, conn = jdg
    malzonek = _malzonek_pit36(przychod="30000.00", koszty="30000.01")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=malzonek)
    assert blad.value.kod == "podatki.pit36_malzonek_koszty"
    assert _liczba_zeznan_pit36(conn) == 0


def test_dane_pit36_koszty_malzonka_rowne_przychodowi_przechodza(jdg):
    """Granica: koszty równe przychodowi (30 000,00 zł) są dopuszczalne i zapisują się."""
    cfg, conn = jdg
    malzonek = _malzonek_pit36(przychod="30000.00", koszty="30000.00")
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=malzonek)
    assert _liczba_zeznan_pit36(conn) == 1


def test_dane_pit36_ujemna_kwota_malzonka_odmawia(jdg):
    """Przychód -100,00 zł to odmowa z nazwą kwoty, nie `IntegrityError` z CHECK `>= 0`."""
    cfg, conn = jdg
    malzonek = _malzonek_pit36(przychod="-100.00", koszty="0.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=malzonek)
    assert blad.value.kod == "podatki.pit36_malzonek_kwota"
    assert "przychodów" in str(blad.value)
    assert _liczba_zeznan_pit36(conn) == 0


def test_wydruk_pit36_pokazuje_zwrot_i_jest_jeden_dla_cli_okna_i_strony():
    """Zwrot 300,00 zł z ulgi na dzieci (poz. 418) przy dopłacie 500,00 zł: do zapłaty 500 - 300 = 200,00 zł
    (poz. 433, 434 po zwrocie). CLI wypisuje `wydruk_zeznania_pit36`, okno i strona `polecenia`, które wołają tę samą funkcję."""
    wynik = uslugi_podatki.ZeznaniePit36Xml(
        rok=ROK,
        sciezka=Path("2026-pit36.xml"),
        sposob_rozliczenia=1,
        podatek_nalezny=Decimal("500.00"),
        podatek_do_zaplaty=Decimal("200.00"),
        nadplata=Decimal("0"),
        dodatkowy_zwrot=Decimal("300.00"),
        zalacznik_pit_o=False,
        sha256="ab" * 32,
    )
    wydruk = uslugi_podatki.wydruk_zeznania_pit36(wynik)
    assert "Dodatkowy zwrot z ulgi na dzieci (poz. 418): 300.00 zł" in wydruk
    assert "Do zapłaty (poz. 433, 434 po zwrocie): 200.00 zł" in wydruk
    assert "Nadpłata" not in wydruk
    assert polecenia.wydruk_kontrolny_xml_pit36(wynik) == wydruk


def _zloz_pit36(conn, *, sha256: str) -> None:
    """Złożenie zeznania PIT-36 za ROK z plikiem o podanym skrócie (jak `zlozenia dodaj --plik-zlozony`)."""
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36",
        zlozono="2027-04-20",
        status="przyjete",
        zrodlo="recznie",
        okres=str(ROK),
        sha256_pliku=sha256,
    )


def test_korekta_pit36_bez_zlozenia_odmawia_i_nie_zapisuje_pliku(jdg):
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10), cel_zlozenia=2)
    assert blad.value.kod == "podatki.korekta_bez_zlozenia"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje").exists()


def test_po_zlozeniu_pierwotny_plik_pit36_nie_jest_nadpisywany(jdg):
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
    pierwotny = uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    _zloz_pit36(conn, sha256=pierwotny.sha256)
    bajty_przed = pierwotny.sciezka.read_bytes()
    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    assert blad.value.kod == "podatki.zeznanie_zlozone"
    assert pierwotny.sciezka.read_bytes() == bajty_przed


def test_korekta_pit36_bez_zmiany_kwot_idzie_obok_zlozonego_z_celem_2(jdg):
    """Podatek korekty równy złożonemu (20 400 zł), więc nadpłaty nie ma i uzasadnienia nie trzeba."""
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
    pierwotny = uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    _zloz_pit36(conn, sha256=pierwotny.sha256)
    korekta = uslugi_podatki.zeznanie_pit36_xml(
        cfg, conn, ROK, dzis=date(2027, 2, 10), cel_zlozenia=2
    )
    assert korekta.sciezka == cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36_korekta.xml"
    assert korekta.cel_zlozenia == 2
    assert korekta.uzasadnienie is None
    assert etree.fromstring(korekta.sciezka.read_bytes()).find(f".//{NS_PIT36}CelZlozenia").text == "2"
    assert pierwotny.sciezka.exists()


def test_korekta_pit36_nadplata_ponad_prog_bez_uzasadnienia_odmowa_z_uzasadnieniem_przechodzi(jdg):
    """Złożony plik miał podatek 30 401 zł, korekta 20 400 zł (jak w pliku z testu wyżej): nadpłata
    30 401 − 20 400 = 10 001 zł, czyli ponad próg 10 000 zł z art. 81 § 2b OP."""
    cfg, conn = jdg
    uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
    zeznanie_plik.zapisz(
        conn,
        rodzaj="PIT-36",
        rok=ROK,
        cel_zlozenia=1,
        sha256="c" * 64,
        zobowiazanie=Decimal("30401"),
        zaliczki_nie_przez_podatnika=Decimal("0"),
    )
    _zloz_pit36(conn, sha256="c" * 64)
    with pytest.raises(PodatkiError, match="art. 81 § 2b") as blad:
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10), cel_zlozenia=2)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"
    assert conn.execute("SELECT COUNT(*) FROM uzasadnienie_korekty").fetchone()[0] == 0
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36_korekta.xml").exists()

    wynik = uslugi_podatki.zeznanie_pit36_xml(
        cfg, conn, ROK, dzis=date(2027, 2, 10), cel_zlozenia=2, uzasadnienie="  Pomyłka w ulgach "
    )
    assert wynik.uzasadnienie == "Pomyłka w ulgach"
    assert [tuple(r) for r in conn.execute("SELECT rodzaj, okres, nadplata FROM uzasadnienie_korekty")] == [
        ("PIT-36", "2026", "10001")
    ]
    assert "Uzasadnienie korekty" in uslugi_podatki.wydruk_zeznania_pit36(wynik)
    assert "Pomyłka w ulgach" in uslugi_podatki.wydruk_zeznania_pit36(wynik)


def test_nazwa_korekty_omija_zlozony_plik(tmp_path):
    """Korekta złożona nie jest nadpisywana: kolejna dostaje numer 2, a potem 3. Plik roboczy
    (niezłożony) z wolną nazwą zostaje pod nazwą bazową, bo nadpisanie roboczego jest zwykłym zapisem."""
    import hashlib

    from eliczydlo.uslugi.podatki import _nazwa_korekty

    baza = "2026-pit36l_korekta.xml"
    (tmp_path / baza).write_bytes(b"zlozona")
    (tmp_path / "2026-pit36l_korekta2.xml").write_bytes(b"druga")
    skrot_pierwszej = hashlib.sha256(b"zlozona").hexdigest()
    skrot_drugiej = hashlib.sha256(b"druga").hexdigest()

    assert _nazwa_korekty(tmp_path, baza, frozenset({skrot_pierwszej})) == "2026-pit36l_korekta2.xml"
    assert _nazwa_korekty(tmp_path, baza, frozenset({skrot_pierwszej, skrot_drugiej})) == "2026-pit36l_korekta3.xml"
    assert _nazwa_korekty(tmp_path, baza, frozenset()) == baza
    assert _nazwa_korekty(tmp_path / "pusty", baza, frozenset({skrot_pierwszej})) == baza


# --- sposób zaliczek małżonka (P_53 kwartalny, P_55 uproszczony) przez usługę i CLI ---
#
# Dochód podatnika 150 000 zł (fixture `jdg`), małżonek bez dochodu. Wspólne rozliczenie: połowa 75 000 zł,
# podatek od niej 0,12 × 75 000 − 3 600 = 5 400 zł, razy dwa = 10 800 zł (P_306).

_MALZONEK_NIP = "1111111111"  # NIP fikcyjny z poprawną sumą kontrolną
PODATEK_WSPOLNY = "10800"


def _dane_z_malzonkiem(cfg, conn, **sposob: str) -> None:
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg,
        conn,
        ROK,
        kontekst=kontekst_testowy("zeznanie PIT-36 w teście"),
        wojewodztwo="mazowieckie",
        powiat="Testowy",
        gmina="Testowo",
        miejscowosc="Testowo",
        kod_pocztowy="00-001",
        nr_domu="1",
        ulica="Testowa",
        malzonek_nip=_MALZONEK_NIP,
        malzonek_imie="Anna",
        malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1982-03-04",
        malzonek_przychod="0",
        malzonek_koszty="0",
        malzonek_zaliczka="0",
        malzonek_skladki_spoleczne="0",
        **sposob,
    )


def _xml_zeznania(cfg, conn) -> etree._Element:
    wynik = uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    return etree.fromstring(wynik.sciezka.read_bytes())


def _pozycja_xml(korzen, nazwa: str) -> str | None:
    element = korzen.find(f".//{NS_PIT36}{nazwa}")
    return None if element is None else element.text


def test_usluga_malzonek_kwartalny_daje_p_53(jdg):
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="kwartalne")

    korzen = _xml_zeznania(cfg, conn)

    assert _pozycja_xml(korzen, "P_6") == "2"
    assert _pozycja_xml(korzen, "P_53") == "1"
    assert _pozycja_xml(korzen, "P_55") is None
    assert _pozycja_xml(korzen, "P_306") == PODATEK_WSPOLNY


def test_usluga_malzonek_uproszczony_daje_p_55(jdg):
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="uproszczone")

    korzen = _xml_zeznania(cfg, conn)

    assert _pozycja_xml(korzen, "P_55") == "1"
    assert _pozycja_xml(korzen, "P_53") is None


def test_usluga_malzonek_miesieczny_nie_ma_zadnej_pozycji_wyboru(jdg):
    # XSD: P_53 to „małżonek wybrał kwartalny”, P_55 to „uproszczony”. Miesięczny nie ma pozycji.
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="miesieczne")

    korzen = _xml_zeznania(cfg, conn)

    assert _pozycja_xml(korzen, "P_53") is None
    assert _pozycja_xml(korzen, "P_55") is None
    assert _pozycja_xml(korzen, "P_306") == PODATEK_WSPOLNY


def test_wspolne_rozliczenie_bez_sposobu_malzonka_odmawia_i_nie_zgaduje(jdg):
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn)

    with pytest.raises(PodatkiError, match="sposobu wpłacania zaliczek małżonka") as blad:
        uslugi_podatki.zeznanie_pit36_xml(cfg, conn, ROK, dzis=date(2027, 2, 10))
    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").exists()


def test_ponowny_zapis_bez_sposobu_zostawia_zapisana_wartosc(jdg):
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="kwartalne")
    _dane_z_malzonkiem(cfg, conn)

    korzen = _xml_zeznania(cfg, conn)

    assert _pozycja_xml(korzen, "P_53") == "1"


def test_zmiana_sposobu_malzonka_nadpisuje_zapisany(jdg):
    cfg, conn = jdg
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="kwartalne")
    _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="uproszczone")

    korzen = _xml_zeznania(cfg, conn)

    assert _pozycja_xml(korzen, "P_55") == "1"
    assert _pozycja_xml(korzen, "P_53") is None


def test_sposob_malzonka_bez_malzonka_odmawia_przed_zapisem(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg,
            conn,
            ROK,
            kontekst=kontekst_testowy("zeznanie PIT-36 w teście"),
            wojewodztwo="mazowieckie",
            powiat="Testowy",
            gmina="Testowo",
            miejscowosc="Testowo",
            kod_pocztowy="00-001",
            nr_domu="1",
            malzonek_sposob_zaliczek="kwartalne",
        )
    assert blad.value.kod == "podatki.pit36_malzonek_niepelny"
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0


def test_nieznany_sposob_malzonka_odmawia_przed_zapisem(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dane_z_malzonkiem(cfg, conn, malzonek_sposob_zaliczek="rocznie")
    assert blad.value.kod == "podatki.pit36_malzonek_sposob"
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0


def test_polecenie_pit36_dane_kwartalny_malzonek_daje_p_53(jdg, tmp_path: Path, capsys):
    plik = tmp_path / "config.toml"
    cfg, conn = jdg
    conn.close()
    dane = [
        "--config", str(plik), "podatki", "pit36-dane", "ustaw", "--rok", "2026",
        "--wojewodztwo", "mazowieckie", "--powiat", "Testowy", "--gmina", "Testowo",
        "--miejscowosc", "Testowo", "--kod-pocztowy", "00-001", "--ulica", "Testowa", "--nr-domu", "1",
        "--malzonek-nip", _MALZONEK_NIP, "--malzonek-imie", "Anna", "--malzonek-nazwisko", "Testowa",
        "--malzonek-data-urodzenia", "1982-03-04", "--malzonek-przychod", "0", "--malzonek-koszty", "0",
        "--malzonek-zaliczka", "0", "--malzonek-skladki-spoleczne", "0",
    ]
    assert main([*dane, "--malzonek-sposob-zaliczek", "kwartalne"]) == 0, capsys.readouterr().out

    assert main(["--config", str(plik), "podatki", "pit36-dane", "pokaz", "--rok", "2026"]) == 0
    assert "sposób zaliczek kwartalne" in capsys.readouterr().out

    # Ponowne `ustaw` bez flagi zostawia zapisany sposób (pominięta opcja nie kasuje wpisu).
    assert main([*dane]) == 0, capsys.readouterr().out
    assert main(["--config", str(plik), "podatki", "pit36-xml", "--rok", "2026"]) == 0
    wyjscie = capsys.readouterr().out
    assert f"Podatek należny (poz. 306): {PODATEK_WSPOLNY} zł" in wyjscie
    korzen = etree.fromstring((cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").read_bytes())
    assert _pozycja_xml(korzen, "P_53") == "1"
    assert _pozycja_xml(korzen, "P_55") is None


_ADRES_CLI = [
    "--wojewodztwo", "mazowieckie", "--powiat", "Testowy", "--gmina", "Testowo",
    "--miejscowosc", "Testowo", "--kod-pocztowy", "00-001", "--ulica", "Testowa", "--nr-domu", "1",
]


def _cli_pit36(plik: Path, *argumenty: str) -> list[str]:
    return ["--config", str(plik), "podatki", *argumenty]


def _dziecko_cli(plik: Path, *dodatki: str) -> list[str]:
    """Dziecko przez cały rok 2026 (12 miesięcy), ulga u podatnika. Dodatki to np. `--ma-orzeczenie nie`."""
    return _cli_pit36(
        plik, "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko", "--imie", "Jan",
        "--nazwisko", "Testowy", "--data-urodzenia", "2015-05-01", "--miesiace", "12", "--odlicza", "podatnik",
        *dodatki,
    )


def _xml_pit36_z_dysku(cfg) -> etree._Element:
    return etree.fromstring((cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").read_bytes())


def test_cli_stan_inny_i_dziecko_daje_zeznanie_z_ulga(jdg_50k, tmp_path: Path, capsys):
    # Podatnik bez małżonka, dochód 50 000 zł, dziecko przez 12 miesięcy: ulga 92,67 zł × 12 = 1 112,04 zł
    # (art. 27f ust. 2 pkt 1 lit. b, próg 56 000 zł). Podatek 50 000 × 12 % − 3 600 = 2 400 zł,
    # 2 400 − 1 112,04 = 1 287,96 zł, zaokrąglone do pełnych złotych: 1 288 zł.
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "inny")) == 0
    assert main(_dziecko_cli(plik)) == 0, capsys.readouterr().out

    assert main(_cli_pit36(plik, "pit36-xml", "--rok", "2026")) == 0, capsys.readouterr().out
    korzen = _xml_pit36_z_dysku(cfg)
    assert _pozycja_xml(korzen, "P_306") == "1288"
    assert korzen.find(f".//{{{pit36_xml.NAMESPACE_PIT_O}}}P_50").text == "1112.04"


def test_cli_slub_w_trakcie_roku_zapisuje_stan_i_daje_ulge_jak_przy_skali(jdg_50k, tmp_path: Path, capsys):
    # Ślub w trakcie roku: próg z lit. b (56 000 zł) liczy się od dochodu podatnika 50 000 zł, więc ulga jest jak
    # przy `inny`: P_306 = 1 288 zł. Stan zapisuje się w tabeli (migracja 0411) i pokazuje się w `pokaz`.
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(
        plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "slub_w_trakcie_roku",
    )) == 0
    assert main(_dziecko_cli(plik)) == 0, capsys.readouterr().out

    assert main(_cli_pit36(plik, "pit36-dane", "pokaz", "--rok", "2026")) == 0
    assert "Stan cywilny: slub_w_trakcie_roku." in capsys.readouterr().out

    assert main(_cli_pit36(plik, "pit36-xml", "--rok", "2026")) == 0, capsys.readouterr().out
    korzen = _xml_pit36_z_dysku(cfg)
    assert _pozycja_xml(korzen, "P_306") == "1288"
    assert korzen.find(f".//{{{pit36_xml.NAMESPACE_PIT_O}}}P_50").text == "1112.04"


def test_cli_stan_cywilny_spoza_trzech_odmawia_przy_wyborze(jdg_50k, tmp_path: Path):
    plik = tmp_path / "config.toml"
    _, conn = jdg_50k
    conn.close()
    with pytest.raises(SystemExit):
        main(_cli_pit36(plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "wdowa"))


def test_cli_dziecko_bez_stanu_cywilnego_odmawia_i_nazywa_flage(jdg_50k, tmp_path: Path, capsys):
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI)) == 0
    assert main(_dziecko_cli(plik)) == 0

    assert main(_cli_pit36(plik, "pit36-xml", "--rok", "2026")) == 1
    wyjscie = capsys.readouterr().out
    assert "--stan-cywilny malzenstwo_caly_rok" in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml").exists()


def test_cli_malzonek_osobno_rowno_112000_daje_ulge(jdg_50k, tmp_path: Path, capsys):
    # Podatnik 50 000 zł i małżonek rozliczający się osobno 62 000 zł: razem 112 000 zł. Próg jest włącznie
    # (art. 27f ust. 2 pkt 1 lit. a: „nie przekroczyły”), więc ulga 1 112,04 zł jest. Podatek 2 400 zł → 1 288 zł.
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(
        plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "malzenstwo_caly_rok",
        "--malzonek-osobno-dochod", "62000,00", "--malzonek-osobno-skladki-spoleczne", "0,00",
    )) == 0
    assert main(_dziecko_cli(plik)) == 0, capsys.readouterr().out

    assert main(_cli_pit36(plik, "pit36-xml", "--rok", "2026")) == 0, capsys.readouterr().out
    korzen = _xml_pit36_z_dysku(cfg)
    assert _pozycja_xml(korzen, "P_306") == "1288"
    assert korzen.find(f".//{{{pit36_xml.NAMESPACE_PIT_O}}}P_50").text == "1112.04"


def test_cli_malzonek_osobno_ponad_112000_nie_daje_ulgi(jdg_50k, tmp_path: Path, capsys):
    # 50 000 zł + 62 000,01 zł = 112 000,01 zł, ponad próg: ulga przepada w całości, podatek 2 400 zł zostaje.
    # Dziecko z `--ma-orzeczenie nie` nie ma progu z orzeczenia, więc program nie pyta, tylko nie daje ulgi.
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(
        plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "malzenstwo_caly_rok",
        "--malzonek-osobno-dochod", "62000,01", "--malzonek-osobno-skladki-spoleczne", "0,00",
    )) == 0
    assert main(_dziecko_cli(plik, "--ma-orzeczenie", "nie")) == 0, capsys.readouterr().out

    assert main(_cli_pit36(plik, "pit36-xml", "--rok", "2026")) == 0, capsys.readouterr().out
    korzen = _xml_pit36_z_dysku(cfg)
    assert _pozycja_xml(korzen, "P_306") == "2400"
    assert korzen.find(f".//{{{pit36_xml.NAMESPACE_PIT_O}}}P_50") is None


def test_cli_dane_osobno_zostaja_przy_ponownym_ustaw_i_usuwaja_sie_flaga(jdg_50k, tmp_path: Path, capsys):
    plik = tmp_path / "config.toml"
    cfg, conn = jdg_50k
    conn.close()
    assert main(_cli_pit36(
        plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--stan-cywilny", "malzenstwo_caly_rok",
        "--malzonek-osobno-dochod", "62000,00", "--malzonek-osobno-skladki-spoleczne", "0,00",
    )) == 0

    # Ponowne `ustaw` bez pól stanu i małżonka osobno zostawia zapisane wartości (pominięta opcja nie kasuje).
    assert main(_cli_pit36(plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI)) == 0
    assert main(_cli_pit36(plik, "pit36-dane", "pokaz", "--rok", "2026")) == 0
    wyjscie = capsys.readouterr().out
    assert "Stan cywilny: malzenstwo_caly_rok." in wyjscie
    assert "dochód 62000.00 zł" in wyjscie

    # Flaga usuwa dochód małżonka osobno; stan zostaje.
    assert main(_cli_pit36(plik, "pit36-dane", "ustaw", "--rok", "2026", *_ADRES_CLI, "--usun-malzonka-osobno")) == 0
    assert main(_cli_pit36(plik, "pit36-dane", "pokaz", "--rok", "2026")) == 0
    wyjscie = capsys.readouterr().out
    assert "Małżonek rozliczający się osobno" not in wyjscie
    assert "Stan cywilny: malzenstwo_caly_rok." in wyjscie


def test_dochod_malzonka_osobno_bez_skladek_odmawia_przed_zapisem(jdg_50k):
    cfg, conn = jdg_50k
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg, conn, ROK, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), wojewodztwo="mazowieckie", powiat="Testowy", gmina="Testowo",
            miejscowosc="Testowo", kod_pocztowy="00-001", nr_domu="1", ulica="Testowa",
            stan_cywilny="malzenstwo_caly_rok", malzonek_osobno_dochod="62000,00",
        )
    assert blad.value.kod == "podatki.pit36_malzonek_osobno_niepelny"
    assert _liczba_zeznan_pit36(conn) == 0


_ADRES_NAPISOWY = dict(
    wojewodztwo="mazowieckie", powiat="Testowy", gmina="Testowo", miejscowosc="Testowo",
    kod_pocztowy="00-001", nr_domu="1", ulica="Testowa",
)


def test_usuniecie_malzonka_osobno_przechodzi_gdy_pola_rowne_zapisanym(jdg_50k):
    """Okno i strona wypełniają pola zapisanymi kwotami, więc zaznaczone usunięcie przy polach równych zapisanym
    kasuje dochód osobno. Zmieniona kwota razem z usunięciem (62000,01 przy zapisanych 62000,00) to odmowa."""
    cfg, conn = jdg_50k
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, ROK, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), **_ADRES_NAPISOWY, stan_cywilny="malzenstwo_caly_rok",
        malzonek_osobno_dochod="62000,00", malzonek_osobno_skladki_spoleczne="0,00",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg, conn, ROK, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), **_ADRES_NAPISOWY, malzonek_osobno_dochod="62000,01",
            malzonek_osobno_skladki_spoleczne="0,00", usun_malzonka_osobno="tak",
        )
    assert blad.value.kod == "podatki.pit36_malzonek_osobno_niepelny"
    assert uslugi_podatki.pola_danych_pit36(cfg, conn, ROK)["malzonek_osobno_dochod"] == "62000,00"

    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, ROK, kontekst=kontekst_testowy("zeznanie PIT-36 w teście"), **_ADRES_NAPISOWY, malzonek_osobno_dochod="62000,00",
        malzonek_osobno_skladki_spoleczne="0,00", usun_malzonka_osobno="tak",
    )
    pola = uslugi_podatki.pola_danych_pit36(cfg, conn, ROK)
    assert "malzonek_osobno_dochod" not in pola
    assert "malzonek_osobno_skladki_spoleczne" not in pola
    assert pola["stan_cywilny"] == "malzenstwo_caly_rok"


_ADRES_PIT36 = dict(
    wojewodztwo="mazowieckie", powiat="Testowy", gmina="Testowo", miejscowosc="Testowo",
    kod_pocztowy="00-001", ulica="Testowa", nr_lokalu="", nr_domu="1",
)


def test_dziennik_pit36_bez_adresu_z_kontekstem_i_znacznikiem_zmiany(jdg):
    """Ręcznie: pierwszy zapis bez porównania (brak znacznika). Drugi zmienia ulicę i numer domu, więc `adres_zmieniony`
    = tak. Trzeci zapisuje to samo co drugi, więc `adres_zmieniony` = nie. Adres (ulica „Testowa”, numer 1 i 7) nie trafia
    do dziennika w żadnym wpisie. Każdy wpis niesie polecenie z koperty (`source` „test”, powód z kontekstu)."""
    cfg, conn = jdg
    kontekst = kontekst_testowy(reason="adres w dzienniku PIT-36")
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst, **_ADRES_PIT36)
    zmieniony = {**_ADRES_PIT36, "ulica": "Nowa", "nr_domu": "7"}
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst, **zmieniony)
    uslugi_podatki.zapisz_dane_pit36_z_napisow(cfg, conn, 2026, kontekst=kontekst, **zmieniony)

    wpisy = conn.execute(
        "SELECT dane_przed, dane_po, command_id, source, reason FROM dziennik_zdarzen "
        "WHERE operacja = ? ORDER BY id",
        ("dane_pit36_zapisane",),
    ).fetchall()
    assert len(wpisy) == 3
    for przed, po, command_id, source, reason in wpisy:
        assert "Testowa" not in (przed or "") + po
        assert "Nowa" not in (przed or "") + po
        assert "ulica" not in (przed or "") + po
        assert "nr_domu" not in (przed or "") + po
        assert command_id is not None
        assert (source, reason) == ("test", "adres w dzienniku PIT-36")
    assert "adres_zmieniony" not in json.loads(wpisy[0][1])
    assert json.loads(wpisy[1][1])["adres_zmieniony"] == "tak"
    assert json.loads(wpisy[2][1])["adres_zmieniony"] == "nie"
    assert len({wpis[2] for wpis in wpisy}) == 1


def test_zapis_pit36_z_kontekstem_innego_podmiotu_odmawia_bez_wpisu(jdg):
    """Kontrola zgodności podmiotu idzie z `operacja`: kontekst innego NIP (1132988888) przy bazie właściciela
    1122003017 odmawia przed zapisem. Dziennik PIT-36 zostaje pusty."""
    cfg, conn = jdg
    with pytest.raises(BazaError):
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg, conn, 2026, kontekst=kontekst_testowy(reason="obcy podmiot", nip="1132988888"), **_ADRES_PIT36
        )
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'dane_pit36_zapisane'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0


_MALZONEK_PIT36 = dict(
    malzonek_nip="80010100109", malzonek_imie="Anna", malzonek_nazwisko="Testowa",
    malzonek_data_urodzenia="1982-03-04", malzonek_przychod="12000,00", malzonek_koszty="500,00",
    malzonek_zaliczka="1500", malzonek_skladki_spoleczne="1645,20",
)


def test_wyczyszczenie_pol_malzonka_przy_zapisanym_sposobie_to_rozliczenie_indywidualne(jdg):
    """Małżonek zapisany ze sposobem „kwartalne”. Użytkownik czyści osiem pól, a lista sposobu nadal pokazuje zapisaną
    wartość, więc formularz wysyła „kwartalne” z powrotem. To rozliczenie indywidualne: małżonka w zeznaniu nie ma,
    a opis mówi „Rozliczenie indywidualne.”. Zapis nie jest odmową."""
    cfg, conn = jdg
    kontekst = kontekst_testowy(reason="małżonek PIT-36")
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, 2026, kontekst=kontekst, **_ADRES_PIT36, **_MALZONEK_PIT36, malzonek_sposob_zaliczek="kwartalne"
    )
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, 2026, kontekst=kontekst, **_ADRES_PIT36, malzonek_sposob_zaliczek="kwartalne"
    )
    assert "malzonek_nip" not in uslugi_podatki.pola_danych_pit36(cfg, conn, 2026)
    assert "Rozliczenie indywidualne." in uslugi_podatki.opis_dane_pit36(cfg, conn, 2026)
    # Połączenie współdzielone z usługami ma `sqlite3.Row`, a Row nie równa się krotce: porównujemy krotkę.
    assert tuple(conn.execute(
        "SELECT malzonek_identyfikator, malzonek_sposob_zaliczek FROM zeznanie_pit36_dane WHERE rok = 2026"
    ).fetchone()) == (None, None)


def test_sposob_inny_niz_zapisany_bez_malzonka_nadal_odmawia(jdg):
    """Małżonek zapisany ze sposobem „kwartalne”. Pola puste, a sposób „miesieczne” (inny niż zapisany) to odmowa:
    program nie zgaduje, że podatnik chce zostawić małżonka bez danych. Zapisany wiersz zostaje bez zmian."""
    cfg, conn = jdg
    kontekst = kontekst_testowy(reason="małżonek PIT-36")
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg, conn, 2026, kontekst=kontekst, **_ADRES_PIT36, **_MALZONEK_PIT36, malzonek_sposob_zaliczek="kwartalne"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg, conn, 2026, kontekst=kontekst, **_ADRES_PIT36, malzonek_sposob_zaliczek="miesieczne"
        )
    assert blad.value.kod == "podatki.pit36_malzonek_niepelny"
    assert tuple(conn.execute(
        "SELECT malzonek_identyfikator IS NOT NULL, malzonek_sposob_zaliczek FROM zeznanie_pit36_dane WHERE rok = 2026"
    ).fetchone()) == (1, "kwartalne")
