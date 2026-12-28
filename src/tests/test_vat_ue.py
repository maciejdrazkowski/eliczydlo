"""Informacje VAT-UE i VAT-UEK: liczby z rejestru, walidacja XSD, odmowy,
korekta względem stanu ZŁOŻONEGO i rejestr złożeń.

Liczby są z jednego okresu i jednej wersji reguł; każda asercja liczbowa
jest policzona ręcznie w komentarzu, nie odtworzona z kodu. Mutacje, które
te testy mają wyłapać (zapisane w WYNIK-vat-ue.md, nie uruchomione lokalnie):
  * zły znak korekty — korekta zmniejszająca ma dać JEST < BYŁO; odwrócony
    znak da JEST > BYŁO i `test_korekta_wdt_...` zawiedzie;
  * pominięty rodzaj transakcji — brak Grupa3 (usługi art. 28b) albo brak
    flagi pośrednika; `test_xml_niesie_wszystkie_rodzaje...` zawiedzie.

Dane testowe: NIP-y są zmyślone (NIP testowy z conftest, numery VAT UE
kontrahentów wymyślone, bez sumy kontrolnej — schema ich nie sprawdza).
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime

import pytest
from lxml import etree

from eliczydlo.bledy import VatUeError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from eliczydlo.vat_ue.model import zmiany as roznica_stanow
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config
from tests.test_parytet_cli_zapisy import _parser as _parser_cli

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd"
_OKRES = "2026-09"
_TNS_VAT_UE = vat_xml.TNS_VAT_UE
_TNS_VAT_UEK = vat_xml.TNS_VAT_UEK
_WYTWORZONO = datetime(2026, 10, 5, 8, 0, 0)


@pytest.fixture
def cfg_i_baza(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _faktura(
    conn,
    nr: int,
    *,
    data: str = "2026-09-15",
    nabywca_nip: str = "123456789",
    kod: str = "DE",
    rodzaj: str = "vat_ue",
    pozycje: tuple[tuple[str, str], ...] = (("0 WDT", "1000.00"),),
    posrednik: int = 0,
    z_dowodem: bool = True,
) -> int:
    """Faktura sprzedaży w PLN z pozycjami, zasilona rejestrem tak jak w
    produkcji (`rv.zasilanie_sprzedaz`). Data wystawienia = data sprzedaży,
    więc okres nie zależy od sporu o datę obowiązku (WYNIK, blokada WDT)."""
    numer = f"FV/2026/{nr}"
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', ?, 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', 'przyjeta', ?, ?, ?, ?)
        """,
        (numer, nr, data, data, nabywca_nip, f"KSEF-{nr}", kod, rodzaj, posrednik),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    for lp, (stawka, netto) in enumerate(pozycje, start=1):
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, ?, 'Usługa', '1', 'szt', ?, ?, ?, '0', ?)
            """,
            (faktura_id, lp, netto, netto, stawka, netto),
        )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    if z_dowodem and any(stawka == "0 WDT" for stawka, _netto in pozycje):
        # Bez dowodu WDT nie wykazuje się jako 0 % w okresie powstania obowiązku. Dowód przychodzi
        # 20. dnia miesiąca po sprzedaży, czyli przed terminem deklaracji za miesiąc sprzedaży.
        miesiac_sprzedazy = date.fromisoformat(data)
        otrzymano = date(miesiac_sprzedazy.year + (miesiac_sprzedazy.month == 12), miesiac_sprzedazy.month % 12 + 1, 20)
        nabycie.zapisz_dowod(
            conn, faktura_sprzedazy_id=faktura_id, rodzaj="WDT", data_otrzymania=otrzymano, dokument="CMR 2026"
        )
    return faktura_id


def _zestaw_wrzesniowy(conn) -> None:
    """Wrzesień 2026: dwóch kontrahentów z UE, jedna usługa art. 28b i jedna
    dostawa w procedurze trójstronnej. Plus nabywca spoza UE (poza zakresem)."""
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _faktura(conn, 2, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "2500.40"),))
    _faktura(conn, 3, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "500.00"),), posrednik=1)
    _faktura(conn, 4, nabywca_nip="12345678901", kod="FR", pozycje=(("0 WDT", "4000.50"),))
    _faktura(conn, 5, nabywca_nip="123456789", kod="DE", pozycje=(("np II", "999.50"),))
    _faktura(conn, 6, nabywca_nip="US123", kod="US", rodzaj="nr_id", pozycje=(("np II", "700.00"),))


def _grupy(root: etree._Element, tns: str, nazwa: str) -> list[etree._Element]:
    return root.findall(f"{{{tns}}}PozycjeSzczegolowe/{{{tns}}}{nazwa}")


def _tekst(el: etree._Element, tns: str, pole: str) -> str:
    return el.find(f"{{{tns}}}{pole}").text


# --- liczby z rejestru ---


def test_stan_z_rejestru_sumuje_per_pozycje_i_zaokragla_raz(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _zestaw_wrzesniowy(conn)

    stan = vat_dane.zbierz(conn, _OKRES)

    # DE, WDT zwykła: 1000,00 + 2500,40 = 3500,40 zł -> 3500 (half-up, raz).
    # DE, WDT pośrednik (flaga 2): 500,00 zł -> 500. Ten sam kontrahent,
    # inna flaga, osobna pozycja (xsd:unique w schemie).
    # FR, WDT zwykła: 4000,50 zł -> 4001 (half-up na .50).
    # DE, usługa art. 28b (np II): 999,50 zł -> 1000.
    # US, np II z nabywcą spoza UE: NIE wchodzi do VAT-UE.
    assert stan.pozycje == {
        ("WDT", "DE", "123456789", 1): 3500,
        ("WDT", "DE", "123456789", 2): 500,
        ("WDT", "FR", "12345678901", 1): 4001,
        ("USL", "DE", "123456789", 0): 1000,
    }
    assert stan.ostrzezenia == ()


def test_zaokraglenie_jest_raz_na_sumie_a_nie_na_fakturach(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    for nr in (1, 2, 3):
        _faktura(conn, nr, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "0.50"),))

    # Trzy faktury po 0,50 zł: suma 1,50 zł -> 2 zł. Zaokrąglenie per faktura
    # dałoby 1+1+1 = 3 zł; to błąd, który doradca wskazał w q3.
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {("WDT", "DE", "123456789", 1): 2}


def test_korekta_ujeta_w_okresie_transakcji_pierwotnej(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-08-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    # Korekta w e-VAT wystawiona we wrześniu zmniejsza WDT sierpniowe o 400 zł.
    # Idzie do informacji sierpnia (okres transakcji), nie września (okres wystawienia).
    korekta = _faktura(conn, 2, data="2026-09-03", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "-400.00"),))
    # Seria FK i TypKorekty 2 (skutek w dacie wystawienia korekty) spełniają CHECK z migracji 0041.
    conn.execute(
        "UPDATE faktura_sprzedazy SET koryguje_fakture_id = ?, seria = 'FK', typ_korekty = 2 WHERE id = ?",
        (korzen, korekta),
    )
    conn.commit()

    assert vat_dane.zbierz(conn, "2026-08").pozycje == {("WDT", "DE", "123456789", 1): 600}
    assert vat_dane.zbierz(conn, "2026-09").pozycje == {}


def _korekta_wprowadza_wdt(conn, nr: int, *, data: str, korygowana: int, pozycja: int, netto: str) -> int:
    """Korekta TypKorekty 1, która zmienia pozycję korygowanej na 0 WDT: para przed (kopia pozycji, `stan_przed` = 1)
    i po (0 WDT, `netto`), jak `faktury/korekta.py`. Korekta niesie serię FK od zapisu, więc okres bierze się z korzenia."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip, nabywca_nip,
            nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik, seria, koryguje_fakture_id, typ_korekty
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', '123456789', 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', 'przyjeta', ?, 'DE', 'vat_ue', 0, 'FK', ?, 1)
        """,
        (f"FK/2026/{nr}", nr, data, data, f"KSEF-K{nr}", korygowana),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    przed = conn.execute(
        "SELECT nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto "
        "FROM pozycja_faktury_sprzedazy WHERE id = ?",
        (pozycja,),
    ).fetchone()
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, stan_przed) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (faktura_id, *przed),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, stan_przed) VALUES (?, 2, 'Usługa', '1', 'szt', ?, ?, '0 WDT', '0', ?, 0)",
        (faktura_id, netto, netto, netto),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def test_korekta_wprowadzajaca_k_21_bez_dowodu_nie_wchodzi_z_dowodem_wchodzi(cfg_i_baza):
    # Pierwotna krajowa 1000,00 zł we wrześniu (23 %). Korekta TypKorekty 1 zmienia ją na WDT 1000,00 zł. Informacja
    # VAT-UE liczy pozycję w okresie transakcji pierwotnej (wrzesień), więc o wejściu decyduje dowód na łańcuch,
    # a nie dowód samej korekty. Bez dowodu: pozycji nie ma, a korekta jest w wykluczeniach. Z dowodem z 10.10.2026
    # (przed terminem września): WDT 1000 zł w informacji za wrzesień.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="PL", pozycje=(("23", "1000.00"),))
    pozycja = conn.execute(
        "SELECT id FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (korzen,)
    ).fetchone()[0]
    korekta = _korekta_wprowadza_wdt(conn, 2, data="2026-09-20", korygowana=korzen, pozycja=pozycja, netto="1000.00")

    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {}
    assert len(stan.wykluczone) == 1
    assert "FK/2026/2" in stan.wykluczone[0]

    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=korekta, rodzaj="WDT", data_otrzymania=date(2026, 10, 10),
        dokument="CMR 3/2026", dzisiaj=date(2026, 10, 12),
    )
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {("WDT", "DE", "123456789", 1): 1000}


def test_pozycja_zaokraglona_do_zera_jest_pominieta_z_ostrzezeniem(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "0.40"),))

    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {}
    assert len(stan.ostrzezenia) == 1


def test_wdt_bez_dowodu_bez_innych_pozycji_odmawia(cfg_i_baza):
    # Jedyna transakcja za okres to 1000 zł WDT bez dowodu wywozu: plik nie ma pozycji, więc odmowa, a w niej ta dostawa.
    cfg, conn = cfg_i_baza
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),), z_dowodem=False)

    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {}
    assert len(stan.wykluczone) == 1
    assert "FV/2026/1" in stan.wykluczone[0]
    assert "1000" in stan.wykluczone[0]
    assert stan.ostrzezenia == stan.wykluczone
    # Jedyna pozycja miesiąca to WDT bez dowodu: informacja nie jest wymagana, bo nie ma czego wysłać. Brak dowodu
    # przed terminem pokazuje skrzynka, a `generuj` nadal ostrzega o wykluczonej dostawie.
    assert uslugi_vat_ue.informacja_wymagana(conn, _OKRES) is False

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "vat_ue.wdt_bez_dowodu"
    assert "FV/2026/1" in str(blad.value)


def test_wdt_z_faktury_bez_stawki_krajowej_pomija_dostawe_z_ostrzezeniem(cfg_i_baza):
    # 1000 zł WDT z 15.09.2026 bez dowodu: obowiązek we wrześniu, stawka krajowa za listopad (art. 42 ust. 12 pkt 2).
    # Za listopad JPK odmawia, a VAT-UE nie odmawia: dostawy nie ma w informacji i jest ostrzeżenie z numerem FV/2026/1.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),), z_dowodem=False)

    stan = vat_dane.zbierz(conn, "2026-11")
    assert stan.pozycje == {}
    assert stan.wykluczone == ()
    assert len(stan.ostrzezenia) == 1
    assert "FV/2026/1" in stan.ostrzezenia[0]
    assert "1000" in stan.ostrzezenia[0]
    assert uslugi_vat_ue.informacja_wymagana(conn, "2026-11") is False

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, "2026-11", "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "vat_ue.brak_transakcji"
    assert "FV/2026/1" in str(blad.value)


def test_wdt_bez_dowodu_nie_blokuje_informacji_z_dowodem(cfg_i_baza):
    # WDT 20 000 zł z dowodem i 5 000 zł bez dowodu, ten sam nabywca z DE. Plik niesie 20 000 zł (pozycja 20000),
    # a 5 000 zł wypada do ostrzeżenia z zapowiedzią korekty VAT-UEK. Suma 25 000 zł nie trafia do pliku.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "20000.00"),))
    _faktura(conn, 2, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "5000.00"),), z_dowodem=False)

    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )

    assert wynik.stan == ((("WDT", "DE", "123456789", 1), 20000),)
    assert len(wynik.ostrzezenia) == 2
    zapowiedz, wdt_bez_dowodu = wynik.ostrzezenia
    assert "VAT-UEK" in zapowiedz and "2026-09" in zapowiedz
    assert "FV/2026/2" in wdt_bez_dowodu
    assert "5000" in wdt_bez_dowodu
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"20000" in xml
    assert b"25000" not in xml


def test_po_dowodzie_vat_uek_niesie_wdt_za_okres_powstania(cfg_i_baza):
    # VAT-UE za wrzesień złożona bez WDT 5 000 zł (brak dowodu). Dowód przychodzi 20.11.2026, po terminie
    # deklaracji za wrzesień (25.10), więc art. 42 ust. 12a: korekta VAT-UEK za wrzesień, a nie za listopad.
    # Liczby: BYŁO 20000 (sama dostawa z dowodem), JEST 20000 + 5000 = 25000.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "20000.00"),))
    bez_dowodu = _faktura(
        conn, 2, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "5000.00"),), z_dowodem=False
    )
    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-24"
    )
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)

    nabycie.zapisz_dowod(
        conn,
        faktura_sprzedazy_id=bez_dowodu,
        rodzaj="WDT",
        data_otrzymania=date(2026, 11, 20),
        dokument="CMR 2/2026",
        dzisiaj=date(2026, 12, 1),
    )

    assert uslugi_vat_ue.korekta_wymagana(conn, _OKRES)
    assert vat_dane.zbierz(conn, "2026-11").pozycje == {}
    korekta = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    assert korekta.zmiany == ((("WDT", "DE", "123456789", 1), 20000, 25000),)
    assert korekta.ostrzezenia == ()
    xml = korekta.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UEK).waliduj(xml).ok


def test_posrednik_trojstronnej_wchodzi_bez_dowodu_wywozu(cfg_i_baza):
    # Pośrednik (P_Dd=2) nie wywozi towaru z Polski, więc brak dowodu wywozu go nie wyłącza: 500 zł wchodzi.
    _cfg, conn = cfg_i_baza
    _faktura(
        conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "500.00"),), posrednik=1, z_dowodem=False
    )

    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {("WDT", "DE", "123456789", 2): 500}
    assert stan.wykluczone == ()


def test_korekta_wdt_bez_dowodu_u_korzenia_nie_wchodzi(cfg_i_baza):
    # Faktura A 1000 zł bez dowodu (wypada), B 5000 zł z dowodem, korekta A -400 zł: informacja to 5000 zł,
    # nie 4600 zł. Bez korekty wypadającej razem z korzeniem suma byłaby -400 zł i blokowała cały okres.
    _cfg, conn = cfg_i_baza
    korzen_a = _faktura(
        conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),), z_dowodem=False
    )
    _faktura(conn, 2, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "5000.00"),))
    # Korekta bez dowodu: dowód na łańcuch liczy się razem z korzeniem, więc korekta z własnym dowodem
    # zmieniłaby wynik (A weszłaby z dowodem korekty).
    korekta = _faktura(
        conn, 3, data="2026-09-20", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "-400.00"),),
        z_dowodem=False,
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET koryguje_fakture_id = ?, seria = 'FK', typ_korekty = 2 WHERE id = ?",
        (korzen_a, korekta),
    )
    conn.commit()

    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {("WDT", "DE", "123456789", 1): 5000}
    assert len(stan.wykluczone) == 2
    assert any("FV/2026/3" in w for w in stan.wykluczone)


def test_wdt_bez_numeru_vat_ue_jest_odmowa(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _faktura(conn, 1, nabywca_nip="123456789", kod="US", rodzaj="nr_id", pozycje=(("0 WDT", "100.00"),))

    with pytest.raises(VatUeError) as blad:
        vat_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "vat_ue.brak_numeru_vat_ue"


def test_ujemna_suma_kontrahenta_jest_odmowa(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "-300.00"),))

    # Zły znak: korekta zmniejszająca nie może wejść do okresu jako ujemna
    # pozycja. Program odmawia, zamiast wysłać -300.
    with pytest.raises(VatUeError) as blad:
        vat_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "vat_ue.ujemna_pozycja"


def test_nabywca_krajowy_z_numerem_vat_ue_jest_odmowa(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _faktura(conn, 1, nabywca_nip="123456789", kod="PL", pozycje=(("np II", "800.00"),))

    # Polski nabywca nie jest podatnikiem z innego państwa UE. Program nie
    # zgaduje: zatrzymuje się i wskazuje fakturę, nie wycina pozycji po cichu.
    with pytest.raises(VatUeError) as blad:
        vat_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "vat_ue.nabywca_krajowy"


# --- XML i XSD ---


def test_xml_niesie_wszystkie_rodzaje_i_przechodzi_xsd(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)

    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )

    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    root = etree.fromstring(xml)
    assert root.tag == f"{{{_TNS_VAT_UE}}}Deklaracja"
    naglowek = root.find(f"{{{_TNS_VAT_UE}}}Naglowek")
    assert _tekst(naglowek, _TNS_VAT_UE, "KodFormularza") == "VAT-UE"
    assert _tekst(naglowek, _TNS_VAT_UE, "Miesiac") == "9"
    assert _tekst(naglowek, _TNS_VAT_UE, "CelZlozenia") == "1"

    # Grupa1 (WDT): trzy pozycje, w tym flaga 2 (pośrednik) przy DE.
    wdt = [(_tekst(g, _TNS_VAT_UE, "P_Da"), _tekst(g, _TNS_VAT_UE, "P_Db"),
            _tekst(g, _TNS_VAT_UE, "P_Dc"), _tekst(g, _TNS_VAT_UE, "P_Dd"))
           for g in _grupy(root, _TNS_VAT_UE, "Grupa1")]
    assert wdt == [
        ("DE", "123456789", "3500", "1"),
        ("DE", "123456789", "500", "2"),
        ("FR", "12345678901", "4001", "1"),
    ]
    # Grupa3 (usługa art. 28b): jedna pozycja, bez flagi.
    uslugi = [(_tekst(g, _TNS_VAT_UE, "P_Ua"), _tekst(g, _TNS_VAT_UE, "P_Ub"),
               _tekst(g, _TNS_VAT_UE, "P_Uc"))
              for g in _grupy(root, _TNS_VAT_UE, "Grupa3")]
    assert uslugi == [("DE", "123456789", "1000")]


def test_xml_vat_uek_przechodzi_xsd_i_niesie_byl_jest(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik_pierwotny = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_pierwotny.sha256, zlozono="2026-10-10"
    )

    # Po złożeniu: DE flaga 1 rośnie o 1000 zł (3500 -> 4500); FR maleje o 1000 zł
    # (4001 -> 3001). Korekta ma dwie zmiany, nie trzy: usługa nie zmieniła się.
    _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _faktura(conn, 8, nabywca_nip="12345678901", kod="FR", pozycje=(("0 WDT", "-1000.00"),))

    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )

    assert wynik.zmiany == (
        (("WDT", "DE", "123456789", 1), 3500, 4500),
        (("WDT", "FR", "12345678901", 1), 4001, 3001),
    )
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UEK).waliduj(xml).ok
    root = etree.fromstring(xml)
    assert root.find(f"{{{_TNS_VAT_UEK}}}Naglowek/{{{_TNS_VAT_UEK}}}KodFormularza").text == "VAT-UEK"
    pary = [(_tekst(g, _TNS_VAT_UEK, "P_DBc"), _tekst(g, _TNS_VAT_UEK, "P_DJc"))
            for g in _grupy(root, _TNS_VAT_UEK, "Grupa1")]
    # Znak: JEST po korekcie zmniejszającej jest MNIEJSZE od BYŁO (3001 < 4001).
    assert pary == [("3500", "4500"), ("4001", "3001")]
    assert wynik.sciezka_xml.name == "VAT-UEK_2026-09_02.xml"


def test_vat_uek_w_czasie_kontroli_odmawia_i_nie_zapisuje_pliku(cfg_i_baza):
    """Kontrola VAT za 09.2026 trwa na dzień generowania (05.10.2026). Korekta informacji VAT-UE
    w tym czasie jest bezskuteczna (art. 81b § 1 pkt 1 i § 2 OP), więc program nie buduje
    VAT-UEK i nie zapisuje wiersza informacji. Bez blokady wygenerowałby ją bez błędu.
    """
    from eliczydlo.bledy import PodatkiError
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik_pierwotny = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_pierwotny.sha256, zlozono="2026-10-10"
    )
    _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    uslugi_postepowania.dodaj(
        conn,
        kontekst_testowy(),
        rodzaj="kontrola",
        organ="US Warszawa-Mokotów",
        podatek="VAT",
        okres_od=_OKRES,
        okres_do=_OKRES,
        data_wszczecia="2026-09-20",
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_vat_ue.generuj(
            cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
        )
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert conn.execute("SELECT COUNT(*) FROM vat_ue_informacja WHERE rodzaj = 'VAT-UEK'").fetchone()[0] == 0


def test_zmiany_bez_roznicy_nie_wchodza(cfg_i_baza):
    _cfg, _conn = cfg_i_baza
    byly = {("WDT", "DE", "123456789", 1): 3500}
    assert roznica_stanow(byly, dict(byly)) == ()
    # Pozycja, która zniknęła w JEST, ma kwotę 0 po stronie JEST.
    assert roznica_stanow(byly, {}) == ((("WDT", "DE", "123456789", 1), 3500, 0),)


# --- odmowy i stan złożony ---


def test_vat_ue_bez_transakcji_nie_powstaje(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, "2026-08", "VAT-UE", kontekst=kontekst_testowy())
    assert blad.value.kod == "vat_ue.brak_transakcji"


def test_vat_uek_bez_zlozonej_informacji_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy())
    assert blad.value.kod == "vat_ue.brak_zlozonej"


def test_druga_vat_ue_po_zlozeniu_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")
    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy())
    assert blad.value.kod == "vat_ue.juz_zlozona"


def test_odnotowanie_zapisuje_zlozenie_i_odrzuca_obcy_skrot(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256="0" * 64, zlozono="2026-10-10")
    assert blad.value.kod == "vat_ue.brak_informacji"

    id_wpisu = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10", identyfikator="UPO-1"
    )
    kanal, rodzaj, zrodlo = conn.execute(
        "SELECT kanal, rodzaj, zrodlo FROM zlozenie WHERE id = ?", (id_wpisu,)
    ).fetchone()
    assert (kanal, rodzaj, zrodlo) == ("inny", "VAT-UE", "recznie")
    assert uslugi_vat_ue.zlozona(conn, _OKRES)

    # Drugie odnotowanie tego samego pliku: informacja już złożona, odmowa.
    with pytest.raises(VatUeError):
        uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-11")


def test_polecenia_vat_ue_posrednik_nie_ma_w_cli():
    # Flaga pośrednika jest w XML (P_23), więc na wystawionej fakturze nie da się jej zmienić poleceniem. Polecenia
    # nie ma: argparse odrzuca je kodem 2, zanim cokolwiek przeczyta z bazy.
    from eliczydlo.__main__ import main

    with pytest.raises(SystemExit) as blad:
        main(["vat-ue", "posrednik", "--faktura", "1", "--stan", "tak"])
    assert blad.value.code == 2


def _co_w_bazie(conn) -> list[tuple[str, str, int]]:
    """Pozycje CO w złożonej informacji VAT-UE: kraj, numer VAT UE i flaga."""
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT p.kraj, p.nr_vat, p.flaga FROM vat_ue_informacja_pozycja AS p "
            "JOIN vat_ue_informacja AS i ON i.id = p.informacja_id "
            "WHERE i.rodzaj = 'VAT-UE' AND p.grupa = 'CO' ORDER BY p.nr_vat"
        ).fetchall()
    ]


def _dziennik_call_off(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'"
    ).fetchone()[0]


def test_cli_odnotuj_call_off_pokazuje_liste_i_zapisuje_tylko_z_aktualnym_kodem(cfg_i_baza, capsys):
    # Wrzesień złożony jako VAT-UE, potem wysyłka do DE987654321. Bez --potwierdzam CLI pokazuje listę i kod, nic nie
    # zapisuje. Stary kod po zmianie rejestru odmawia. Aktualny kod zapisuje pozycję CO i dziennik. Sprawdzane są wiersze
    # w bazie, nie tylko tekst wyjścia.
    from eliczydlo.__main__ import main

    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=False)
    conn.commit()
    argumenty = ["--config", str(_zapisz_config(cfg.katalog_glowny)), "vat-ue", "odnotuj-call-off", "--okres", _OKRES]

    assert main(argumenty) == 0
    wydruk = capsys.readouterr().out
    assert "DE 987654321 (wysyłka): doszła" in wydruk
    stary_kod = wydruk.split("Kod listy: ")[1].split()[0]
    assert _co_w_bazie(conn) == []
    assert _dziennik_call_off(conn) == 0

    # Po pokazaniu listy wysyłka do drugiego nabywcy zmienia rejestr: stary kod nie odnotowuje już tej listy.
    _wysylka_call_off(cfg, conn, data="2026-09-25", nr="111222333")
    conn.commit()
    assert main(argumenty + ["--potwierdzam", stary_kod]) == 1
    assert "zmieniły się od listy" in capsys.readouterr().out
    assert _co_w_bazie(conn) == []
    assert _dziennik_call_off(conn) == 0

    assert main(argumenty) == 0
    wydruk = capsys.readouterr().out
    assert wydruk.index("DE 111222333 (wysyłka): doszła") < wydruk.index("DE 987654321 (wysyłka): doszła")
    aktualny_kod = wydruk.split("Kod listy: ")[1].split()[0]
    assert aktualny_kod != stary_kod

    assert main(argumenty + ["--potwierdzam", aktualny_kod]) == 0
    wydruk = capsys.readouterr().out
    assert "Zmienione pozycje: 2." in wydruk
    assert _co_w_bazie(conn) == [("DE", "111222333", 1), ("DE", "987654321", 1)]
    assert _dziennik_call_off(conn) == 1
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)


# --- terminarz i skrzynka ---


def test_termin_vat_ue_przypada_na_25_i_przesuwa_sie_na_dzien_roboczy():
    # Art. 100 ust. 3 ustawy o VAT (Dz.U. 2026 poz. 1263): „Informacje
    # podsumowujące składa się za okresy miesięczne, za pomocą środków
    # komunikacji elektronicznej, w terminie do 25. dnia miesiąca
    # następującego po miesiącu, w którym: 1) powstał obowiązek podatkowy
    # z tytułu dokonania transakcji, o których mowa w ust. 1 pkt 1–4".
    # Art. 12 § 5 Ordynacji podatkowej (Dz.U. 2026 poz. 622, t.j.):
    # „Jeżeli ostatni dzień terminu przypada na sobotę lub dzień ustawowo
    # wolny od pracy, za ostatni dzień terminu uważa się następny dzień po
    # dniu lub dniach wolnych od pracy, chyba że ustawy podatkowe stanowią
    # inaczej" — ustawa o VAT wyjątku dla art. 100 ust. 3 nie przewiduje.
    # 25.10.2026 to niedziela; termin przesuwa się na poniedziałek 26.10.
    termin = terminarz_model.termin_vat_ue("2026-09")
    assert termin.data_ustawowa == date(2026, 10, 25)
    assert termin.data == date(2026, 10, 26)


def test_skrzynka_pokazuje_vat_ue_za_poprzedni_miesiac_dopoki_nie_zlozony(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    dzisiaj = date(2026, 10, 5)

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, okres="2026-10")
    tytuly = [p.identyfikator for p in skrzynka.pozycje]
    assert "vat-ue:2026-09" in tytuly

    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, okres="2026-10")
    assert "vat-ue:2026-09" not in [p.identyfikator for p in skrzynka.pozycje]


def test_vat_ue_sprzed_dwoch_miesiecy_nie_znika_po_zmianie_miesiaca(cfg_i_baza):
    # Wrzesień 2026 z WDT (`_zestaw_wrzesniowy`), VAT-UE niezłożona. Z 5.11.2026 okres domyślny to listopad,
    # a miesiąc poprzedni to październik, bez WDT. Wrzesień musi zostać na liście jako osobna pozycja.
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 11, 5))
    pozycje = [p for p in skrzynka.pozycje if p.identyfikator == "vat-ue:2026-09"]
    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2026, 10, 26)
    assert not [p for p in skrzynka.pozycje if p.identyfikator == "vat-ue:2026-10"]


def test_okres_zly_kszta_t_jest_odmowa():
    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.sprawdz_okres("2026-13")
    assert blad.value.kod == "vat_ue.zly_okres"


def test_plik_i_wpis_informacji_opisuja_ten_sam_stan(cfg_i_baza):
    # Plik i wiersz informacji powstają razem: skrót w bazie zgadza się z bajtami
    # pliku, a pozycje w bazie sumują się do tego, co trafiło do XML.
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)

    wpisy = uslugi_vat_ue.stan(conn, _OKRES)
    assert [w.sha256 for w in wpisy] == [wynik.sha256]
    assert hashlib.sha256(wynik.sciezka_xml.read_bytes()).hexdigest() == wynik.sha256

    # 3500 + 500 + 4001 + 1000 = 9001 zł: suma pozycji wpisanych do bazy.
    suma_w_bazie = conn.execute(
        "SELECT SUM(kwota) FROM vat_ue_informacja_pozycja WHERE informacja_id = ?",
        (wpisy[0].id,),
    ).fetchone()[0]
    assert suma_w_bazie == 9001
    assert sum(kwota for _klucz, kwota in wynik.stan) == 9001


def test_korekta_pozycji_nowej_i_usunietej_niesie_tylko_jedna_strone(cfg_i_baza):
    # Wrzesień 2026, złożona informacja: WDT DE 1000,00 zł (flaga 1) i WDT FR 2500,00 zł.
    # Po złożeniu faktura DE anulowana (usunięta z informacji) i dodana nowa WDT DE 700,00 zł
    # z flagą 2 (pośrednik), czyli inna pozycja o tym samym kraju. Ręcznie:
    #   klucz (WDT, DE, 123456789, 1): BYŁO 1000, JEST 0    -> tylko BYŁO 1000
    #   klucz (WDT, DE, 123456789, 2): BYŁO 0,   JEST 700   -> tylko JEST 700
    #   klucz (WDT, FR, 12345678901, 1): BYŁO 2500, JEST 2500 -> bez zmiany, nie wchodzi
    # Stary kod wpisywał przy każdej pozycji obie strony, z zerem po stronie nieobecnej.
    cfg, conn = cfg_i_baza
    usunieta = _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _faktura(conn, 2, nabywca_nip="12345678901", kod="FR", pozycje=(("0 WDT", "2500.00"),))
    wynik_pierwotny = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_pierwotny.sha256, zlozono="2026-10-10"
    )

    # Dowód wywozu wskazuje fakturę kluczem obcym bez ON DELETE (migracja 0168), więc idzie pierwszy.
    conn.execute("DELETE FROM dowod_wdt_eksportu WHERE faktura_sprzedazy_id = ?", (usunieta,))
    conn.execute("DELETE FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (usunieta,))
    conn.execute("DELETE FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (usunieta,))
    conn.execute("DELETE FROM faktura_sprzedazy WHERE id = ?", (usunieta,))
    conn.commit()
    _faktura(conn, 3, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "700.00"),), posrednik=1)

    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )

    assert wynik.zmiany == (
        (("WDT", "DE", "123456789", 1), 1000, 0),
        (("WDT", "DE", "123456789", 2), 0, 700),
    )
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UEK).waliduj(xml).ok
    root = etree.fromstring(xml)
    grupy = _grupy(root, _TNS_VAT_UEK, "Grupa1")
    assert len(grupy) == 2
    # Pozycja usunięta niesie tylko BYŁO: brak bloku JEST, a kwota BYŁO to 1000.
    usunieta_xml, nowa_xml = grupy
    assert usunieta_xml.find(f"{{{_TNS_VAT_UEK}}}P_DBa") is not None
    assert _tekst(usunieta_xml, _TNS_VAT_UEK, "P_DBc") == "1000"
    assert usunieta_xml.find(f"{{{_TNS_VAT_UEK}}}P_DJa") is None
    assert usunieta_xml.find(f"{{{_TNS_VAT_UEK}}}P_DJc") is None
    # Pozycja nowa niesie tylko JEST: brak bloku BYŁO, a kwota JEST to 700.
    assert nowa_xml.find(f"{{{_TNS_VAT_UEK}}}P_DBa") is None
    assert nowa_xml.find(f"{{{_TNS_VAT_UEK}}}P_DBc") is None
    assert _tekst(nowa_xml, _TNS_VAT_UEK, "P_DJc") == "700"
    # Brak fikcyjnej połówki zerowej po żadnej stronie.
    assert "<" + "P_DBc>0<" not in xml.decode("utf-8")
    assert "<" + "P_DJc>0<" not in xml.decode("utf-8")


def test_naprawa_vat_ue_przechodzi_przez_parser_cli():
    """Polecenia z pola `naprawa` pozycji VAT-UE przechodzą przez parser CLI. Przed poprawką `vat-ue zloz`
    nie miało `--zlozono` (wymagany w `__main__`), więc argparse odrzucał polecenie, które pozycja sama podaje."""
    naprawa = uslugi_skrzynka._pozycja_vat_ue("2026-09", "VAT-UE", date(2026, 11, 5)).naprawa
    generuj, zloz = naprawa.split("; po złożeniu: ")
    parser = _parser_cli()
    parser.parse_args(generuj.removeprefix("python -m eliczydlo ").split())
    ns = parser.parse_args(
        zloz.removeprefix("python -m eliczydlo ")
        .replace("RRRR-MM-DD", "2026-11-25")
        .replace("<skrót>", "a" * 64)
        .split()
    )
    assert (ns.okres, ns.zlozono, ns.sha256) == ("2026-09", "2026-11-25", "a" * 64)


# --- odrzucone złożenie i zapis pliku ---


def test_odrzucone_zlozenie_nie_blokuje_nowej_vat_ue(cfg_i_baza):
    """Urząd odrzucił złożenie: informacja nie jest złożona, więc nowa VAT-UE powstaje (a nie `juz_zlozona`).
    Stan jak w `test_plik_i_wpis_informacji_opisuja_ten_sam_stan`: 3500 + 500 + 4001 + 1000 = 9001 zł, każda pozycja
    zaokrąglona osobno."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    id_wpisu = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10"
    )
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst_testowy(), id_wpisu=id_wpisu, status="odrzucone")

    assert not uslugi_vat_ue.zlozona(conn, _OKRES)
    ponowna = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert ponowna.sciezka_xml.name == "VAT-UE_2026-09_02.xml"
    assert uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=ponowna.sha256, zlozono="2026-10-12"
    )
    assert uslugi_vat_ue.zlozona(conn, _OKRES)


def test_odrzucona_korekta_nie_jest_bylo_dla_nastepnej_vat_uek(cfg_i_baza):
    """BYŁO to ostatnia złożona informacja, której złożenie nie jest odrzucone. Odrzucona VAT-UEK nie wchodzi do BYŁO:
    kolejna korekta liczy różnicę względem VAT-UE, tak samo jak pierwsza.
    WDT DE: 1000,00 + 2500,40 = 3500,40 zł -> 3500 (VAT-UE), po dodaniu 250,00 zł: 3750,40 zł -> 3750."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik_a = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_a.sha256, zlozono="2026-10-10")

    _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "250.00"),))
    wynik_b = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert wynik_b.zmiany == ((("WDT", "DE", "123456789", 1), 3500, 3750),)
    id_b = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_b.sha256, zlozono="2026-10-12"
    )
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst_testowy(), id_wpisu=id_b, status="odrzucone")

    wynik_c = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert wynik_c.zmiany == wynik_b.zmiany


def test_druga_vat_uek_bierze_byl_z_pierwszej_zlozonej_korekty(cfg_i_baza):
    """BYŁO to ostatnia złożona informacja, czyli VAT-UEK nr 1, a nie VAT-UE pierwotna. Po VAT-UE DE flaga 1 = 3500
    (1000,00 + 2500,40 = 3500,40 zł). Faktura 1000,00 zł, VAT-UEK nr 1: BYŁO 3500, JEST 4500 (4500,40 zł), ta korekta zostaje złożona.
    Faktura 250,00 zł, VAT-UEK nr 2: BYŁO 4500 (z nr 1), JEST 4750 (4750,40 zł). Gdyby BYŁO wzięło VAT-UE, byłoby 3500."""
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik_a = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_a.sha256, zlozono="2026-10-10")

    _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wynik_b = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert wynik_b.zmiany == ((("WDT", "DE", "123456789", 1), 3500, 4500),)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik_b.sha256, zlozono="2026-10-12")

    _faktura(conn, 8, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "250.00"),))
    wynik_c = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert wynik_c.zmiany == ((("WDT", "DE", "123456789", 1), 4500, 4750),)
    xml = wynik_c.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UEK).waliduj(xml).ok
    root = etree.fromstring(xml)
    pary = [(_tekst(g, _TNS_VAT_UEK, "P_DBc"), _tekst(g, _TNS_VAT_UEK, "P_DJc"))
            for g in _grupy(root, _TNS_VAT_UEK, "Grupa1")]
    assert pary == [("4500", "4750")]


def test_skrzynka_pokazuje_vat_uek_gdy_zlozona_informacja_przestala_sie_zgadzac(cfg_i_baza):
    """Po złożeniu VAT-UE za wrzesień dostawa WDT 250,00 zł trafia do września (korekta albo spóźniony dowód).
    Skrzynka pokazuje VAT-UEK do złożenia; przed zmianą rejestru nie pokazuje nic."""
    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")
    dzisiaj = date(2026, 10, 5)

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, okres="2026-10")
    assert "vat-ue:2026-09" not in [p.identyfikator for p in skrzynka.pozycje]

    _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "250.00"),))
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, okres="2026-10")
    pozycja = next(p for p in skrzynka.pozycje if p.identyfikator == "vat-ue:2026-09")
    assert pozycja.tytul.startswith("VAT-UEK za 2026-09")


def _wysylka_call_off(cfg, conn, *, data: str, nr: str = "987654321") -> None:
    """Wysyłka do magazynu (art. 13h) do nabywcy DE `nr` (domyślnie DE987654321), z ewidencją jak w rejestrze call-off."""
    uslugi_rejestr_vat.zapisz_call_off(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        nazwa_nabywcy="Muster GmbH",
        nr_vat_nabywcy=f"DE{nr}",
        nr_vat_wlasny="DE123456789",
        data_wysylki=data,
        data_wprowadzenia=data,
        wartosc="15000,00",
        adres_magazynu="Lagerstrasse 1, 10115 Berlin",
        opis="pompy hydrauliczne",
        ilosc="120 sztuk",
    )


def test_druga_wysylka_call_off_do_tego_samego_nabywcy_nie_daje_korekty(cfg_i_baza):
    # Ręcznie: dwie wysyłki do DE987654321 w 2026-09 (10.09 i 20.09). Pozycja call-off nie ma kwoty w XML, więc niesie
    # obecność (1), a nie liczbę wysyłek (2). Po złożeniu VAT-UE druga wysyłka nie zmienia stanu: nie ma VAT-UEK.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _zestaw_wrzesniowy(conn)
    _wysylka_call_off(cfg, conn, data="2026-09-10")
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")

    _wysylka_call_off(cfg, conn, data="2026-09-20")

    assert vat_dane.zbierz(conn, _OKRES).pozycje[("CO", "DE", "987654321", 1)] == 1
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)
    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "vat_ue.brak_zmian"


def test_zlozona_pozycja_call_off_z_liczba_wieksza_niz_1_nie_daje_falszywej_korekty(cfg_i_baza):
    # Informacja złożona przed zmianą niesie CO z liczbą 2 (dwie wysyłki zsumowane). Plik nie ma kwoty dla CO, więc
    # złożony stan to obecność (1). Przy jednej wysyłce w rejestrze korekta nie jest potrzebna.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _zestaw_wrzesniowy(conn)
    _wysylka_call_off(cfg, conn, data="2026-09-10")
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")
    conn.execute("UPDATE vat_ue_informacja_pozycja SET kwota = 2 WHERE grupa = 'CO'")
    conn.commit()

    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)


def _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, *, z_wdt: bool) -> None:
    """Wrzesień złożony jako VAT-UE, potem wysyłka call-off do DE987654321 i (jeśli `z_wdt`) dostawa WDT DE 250,00 zł.
    Ręcznie: WDT DE 123456789 zwykła to 1000,00 + 2500,40 = 3500,40 zł -> 3500 zł w VAT-UE, a po dostawie 3750,40 zł -> 3750 zł."""
    oznacz_profil_vat(conn)
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10")
    if z_wdt:
        _faktura(conn, 7, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "250.00"),))
    _wysylka_call_off(cfg, conn, data="2026-09-20")


def _kod(conn, okres: str = _OKRES) -> str:
    """Kod listy call-off, jaki widzi człowiek w odmowie, w ostrzeżeniu i na stronie."""
    return uslugi_vat_ue.lista_call_off(conn, okres).kod


def test_korekta_vat_uek_z_inna_zmiana_pomija_call_off_z_ostrzezeniem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=True)

    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)

    assert wynik.zmiany == ((("WDT", "DE", "123456789", 1), 3500, 3750),)
    root = etree.fromstring(wynik.sciezka_xml.read_bytes())
    assert len(_grupy(root, _TNS_VAT_UEK, "Grupa1")) == 1
    assert _grupy(root, _TNS_VAT_UEK, "Grupa4") == []
    assert any(
        "DE 987654321 (wysyłka): doszła" in o and f"--potwierdzam {_kod(conn)}" in o for o in wynik.ostrzezenia
    )


def test_sama_zmiana_call_off_nie_daje_pliku_vat_uek(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=False)

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "vat_ue.call_off_korekta"
    assert "DE 987654321 (wysyłka): doszła" in str(blad.value)
    assert f"--potwierdzam {_kod(conn)}" in str(blad.value)
    assert conn.execute("SELECT count(*) FROM vat_ue_informacja WHERE okres = ?", (_OKRES,)).fetchone()[0] == 1

    assert uslugi_vat_ue.korekta_wymagana(conn, _OKRES)
    lista = uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=_kod(conn), kontekst=kontekst_testowy())
    assert lista.opisy() == ("DE 987654321 (wysyłka): doszła",)
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)
    with pytest.raises(VatUeError) as ponownie:
        uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=lista.kod, kontekst=kontekst_testowy())
    assert ponownie.value.kod == "vat_ue.brak_zmian"


def test_lista_call_off_pokazuje_doszla_i_zniknela(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=False)
    zlozona_id = conn.execute("SELECT id FROM vat_ue_informacja WHERE okres = ?", (_OKRES,)).fetchone()[0]
    # Pozycja w złożonej informacji, której rejestr już nie zna: na liście zniknęła.
    conn.execute(
        "INSERT INTO vat_ue_informacja_pozycja (informacja_id, grupa, kraj, nr_vat, flaga, kwota) "
        "VALUES (?, 'CO', 'FR', '555666777', 1, 1)",
        (zlozona_id,),
    )
    conn.commit()

    lista = uslugi_vat_ue.lista_call_off(conn, _OKRES)
    assert lista.opisy() == ("DE 987654321 (wysyłka): doszła", "FR 555666777 (wysyłka): zniknęła")


def test_odnotowanie_ze_starym_kodem_odmawia_i_nic_nie_zmienia(cfg_i_baza):
    # Lista pokazana, potem nowa wysyłka do innego nabywcy. Kod pokazanej listy nie może odnotować listy, która jest teraz.
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=False)
    pokazana = uslugi_vat_ue.lista_call_off(conn, _OKRES)
    assert pokazana.opisy() == ("DE 987654321 (wysyłka): doszła",)

    _wysylka_call_off(cfg, conn, data="2026-09-25", nr="111222333")
    wiersze_przed = conn.execute("SELECT count(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'").fetchone()[0]
    dziennik_przed = conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'"
    ).fetchone()[0]

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=pokazana.kod, kontekst=kontekst_testowy())
    assert blad.value.kod == "vat_ue.lista_zmieniona"
    assert "DE 111222333 (wysyłka): doszła" in str(blad.value)
    assert conn.execute("SELECT count(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'").fetchone()[0] == wiersze_przed
    assert (
        conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'").fetchone()[0]
        == dziennik_przed
    )

    nowa = uslugi_vat_ue.lista_call_off(conn, _OKRES)
    assert nowa.kod != pokazana.kod
    assert nowa.opisy() == ("DE 111222333 (wysyłka): doszła", "DE 987654321 (wysyłka): doszła")
    odnotowana = uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=nowa.kod, kontekst=kontekst_testowy())
    assert odnotowana.opisy() == nowa.opisy()
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)


def test_call_off_odnotowana_przed_vat_uek_zamyka_korekte(cfg_i_baza):
    # Kolejność pierwsza: CO odnotowane, zanim złożono VAT-UEK. Po odnotowaniu CO WDT nadal różni się od
    # złożonej VAT-UE, więc korekta jest do złożenia; po złożeniu VAT-UEK nie ma już nic do korekty.
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=True)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)

    lista = uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=_kod(conn), kontekst=kontekst_testowy())
    assert lista.opisy() == ("DE 987654321 (wysyłka): doszła",)
    assert uslugi_vat_ue.korekta_wymagana(conn, _OKRES)

    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-12")
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)


def test_call_off_odnotowana_po_vat_uek_zostaje_korekta_do_zlozenia(cfg_i_baza):
    # Kolejność druga: VAT-UEK złożona bez CO, więc skrzynka pokazuje korektę CO. Po odnotowaniu CO korekta znika.
    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=True)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    uslugi_vat_ue.odnotuj(conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-12")
    assert uslugi_vat_ue.korekta_wymagana(conn, _OKRES)

    lista = uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=_kod(conn), kontekst=kontekst_testowy())
    assert lista.opisy() == ("DE 987654321 (wysyłka): doszła",)
    assert not uslugi_vat_ue.korekta_wymagana(conn, _OKRES)


def test_odnotowanie_wyrownuje_co_w_wczesniejszej_zlozonej_a_odrzucona_vat_uek_nie_wraca(cfg_i_baza):
    # VAT-UE złożona bez CO, potem VAT-UEK mieszana (WDT i wysyłka), też złożona. Odnotowanie CO wyrównuje CO
    # w obu złożonych informacjach. Po odrzuceniu VAT-UEK BYŁO wraca do VAT-UE i porównanie CO nic nie pokazuje.
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = cfg_i_baza
    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=True)
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UEK", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    zlozenie_uek = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-12"
    )

    uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod=_kod(conn), kontekst=kontekst_testowy())
    co_w_vat_ue = conn.execute(
        "SELECT p.kraj, p.nr_vat FROM vat_ue_informacja_pozycja AS p "
        "JOIN vat_ue_informacja AS i ON i.id = p.informacja_id WHERE i.rodzaj = 'VAT-UE' AND p.grupa = 'CO'"
    ).fetchall()
    assert [tuple(w) for w in co_w_vat_ue] == [("DE", "987654321")]

    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst_testowy(), id_wpisu=zlozenie_uek, status="odrzucone")
    assert uslugi_vat_ue.lista_call_off(conn, _OKRES).pozycje == ()


def test_odrzucona_przez_urzad_informacja_nie_jest_pokazywana_jako_zlozona(cfg_i_baza):
    # VAT-UE za wrzesień odnotowana, potem urząd ją odrzucił. `stan` ma pokazać `odrzucone` i `zlozono` = False, a
    # nie stare True z samego zlozenie_id. Przed poprawką pokazywał `zlozono` = True.
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    id_wpisu = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10"
    )
    assert uslugi_vat_ue.stan(conn, _OKRES)[0].zlozono is True

    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst_testowy(), id_wpisu=id_wpisu, status="odrzucone")

    wpis = uslugi_vat_ue.stan(conn, _OKRES)[0]
    assert wpis.zlozono is False
    assert wpis.odrzucone is True


def test_cli_lista_pokazuje_odrzucona_informacje_slowem_odrzucone(cfg_i_baza, tmp_path, capsys):
    # Ta sama informacja co w teście usługi: po odrzuceniu `vat-ue lista` ma napisać „odrzucone”, tak jak okno i strona.
    # Przed poprawką CLI pisał „odrzucona przez urząd”, a okno i strona „odrzucone”.
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wynik = uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)
    id_wpisu = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres=_OKRES, sha256=wynik.sha256, zlozono="2026-10-10"
    )
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst_testowy(), id_wpisu=id_wpisu, status="odrzucone")
    capsys.readouterr()

    assert main(["--config", str(tmp_path / "config.toml"), "vat-ue", "lista", "--okres", _OKRES]) == 0

    wyjscie = capsys.readouterr().out
    assert "odrzucone" in wyjscie
    assert "odrzucona przez urząd" not in wyjscie


def test_zlozenie_przed_koncem_okresu_odmawia_i_nie_zapisuje_wpisu(cfg_i_baza):
    # VAT-UE za marzec 2026 nie może być złożona 20.03.2026: okres kończy się 31.03. Odmowa przed zapisem wpisu
    # w `zlozenie` i przed zmianą wiersza informacji. Przed poprawką odnotowanie przechodziło.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, data="2026-03-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wynik = uslugi_vat_ue.generuj(
        cfg, conn, "2026-03", "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=datetime(2026, 4, 5, 8, 0, 0)
    )
    przed = conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0]

    with pytest.raises(VatUeError) as blad:
        uslugi_vat_ue.odnotuj(
            conn, kontekst=kontekst_testowy(), okres="2026-03", sha256=wynik.sha256, zlozono="2026-03-20"
        )

    assert blad.value.kod == "vat_ue.zlozenie_przed_koncem_okresu"
    assert "2026-03-20" in str(blad.value) and "2026-03-31" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == przed
    assert conn.execute(
        "SELECT zlozenie_id FROM vat_ue_informacja WHERE id = ?", (conn.execute("SELECT id FROM vat_ue_informacja").fetchone()[0],)
    ).fetchone()[0] is None


def test_odnotowanie_w_pierwszym_dniu_po_okresie_przechodzi(cfg_i_baza):
    # Granica: 1.04.2026 to pierwszy dzień po okresie marca, więc odnotowanie idzie normalnie.
    cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    _faktura(conn, 1, data="2026-03-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wynik = uslugi_vat_ue.generuj(
        cfg, conn, "2026-03", "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=datetime(2026, 4, 5, 8, 0, 0)
    )

    zlozenie_id = uslugi_vat_ue.odnotuj(
        conn, kontekst=kontekst_testowy(), okres="2026-03", sha256=wynik.sha256, zlozono="2026-04-01"
    )

    assert zlozenie_id is not None


def test_odnotowanie_bez_kodu_i_bez_zlozonej_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(VatUeError) as bez_zlozonej:
        uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod="x", kontekst=kontekst_testowy())
    assert bez_zlozonej.value.kod == "vat_ue.brak_zlozonej"

    _zlozona_vat_ue_potem_zmiana_call_off(cfg, conn, z_wdt=False)
    with pytest.raises(VatUeError) as bez_kodu:
        uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=_OKRES, kod="", kontekst=kontekst_testowy())
    assert bez_kodu.value.kod == "vat_ue.brak_potwierdzenia"
    assert conn.execute("SELECT count(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'").fetchone()[0] == 0
    assert uslugi_vat_ue.korekta_wymagana(conn, _OKRES)



def test_zapis_pliku_padl_zostaje_do_ponowienia_a_wpis_dziennika_jest(cfg_i_baza, monkeypatch):
    """Plik informacji idzie przez `core.plik_wyniku`: wiersz, wpis dziennika i bajty w `plik_oczekujacy` powstają
    w jednej transakcji. Gdy dysk odmówi, wiersz i wpis zostają, a `ponow_oczekujace` (`plik ponow`) dopisuje plik,
    którego skrót zgadza się z wierszem informacji."""
    from eliczydlo.core import plik_wyniku

    cfg, conn = cfg_i_baza
    _zestaw_wrzesniowy(conn)

    def dysk_pelny(sciezka, bajty):
        raise OSError("dysk pełny")

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", dysk_pelny)
    with pytest.raises(plik_wyniku.PlikWynikuError):
        uslugi_vat_ue.generuj(cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO)

    assert conn.execute("SELECT count(*) FROM vat_ue_informacja").fetchone()[0] == 1
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_wygenerowana' AND encja = 'vat_ue_informacja'"
    ).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM plik_oczekujacy").fetchone()[0] == 1

    monkeypatch.undo()
    zapisane, bledy = plik_wyniku.ponow_oczekujace(conn)
    assert bledy == []
    assert len(zapisane) == 1
    skrot_w_wierszu = conn.execute("SELECT sha256 FROM vat_ue_informacja").fetchone()[0]
    assert hashlib.sha256(zapisane[0].read_bytes()).hexdigest() == skrot_w_wierszu


def test_odrzucona_wdt_nie_wchodzi_do_wywozow_jpk_ani_vat_ue(cfg_i_baza):
    # Ta sama WDT 1000 zł co niżej. JPK bierze wywozy z `wywoz_do_okresu`, a wiersz rejestru zostaje po odrzuceniu,
    # więc bez filtra na status wiersz K_21 wróciłby do JPK. Kontrola przed odrzuceniem: wiersz w 2026-09 jest.
    # Profil VAT jest potrzebny: bez niego metoda JPK jest nieznana i wywoz nie wykazuje dostawy (reguła 5).
    _cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    faktura_id = _faktura(conn, 11, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    wiersze, _odmowy = nabycie.wywoz_do_okresu(conn, _OKRES)
    assert [ogniwo["faktura_sprzedazy_id"] for ogniwo, _kwoty in wiersze] == [faktura_id]

    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (faktura_id,))
    conn.commit()

    assert nabycie.wywoz_do_okresu(conn, _OKRES) == ((), ())
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {}


def test_odrzucona_w_dosylce_wdt_nie_wchodzi_do_informacji_vat_ue(cfg_i_baza):
    # WDT 1000 zł z dowodem wywozu w okresie 2026-09. KSeF odrzuca fakturę w dosyłce, więc status to 'odrzucona',
    # a wiersz rejestru zostaje do zastępczej. Ręcznie: informacja za wrzesień nie może wykazać 1000 zł.
    _cfg, conn = cfg_i_baza
    oznacz_profil_vat(conn)
    faktura_id = _faktura(conn, 9, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    assert vat_dane.zbierz(conn, _OKRES).pozycje != {}
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (faktura_id,))
    conn.commit()

    assert vat_dane.zbierz(conn, _OKRES).pozycje == {}
