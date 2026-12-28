"""Ekran `faktury_zakup` na stronie: pobranie z KSeF przez kolejkę
workera, księgowanie (KPiR), dekretacja (księgi handlowe), pominięcie i
cofnięcie pominięcia, pobranie XML. Każda operacja mutująca ma dowód
skutku w bazie i jeden skutek na token.

Lista ma własny test w `test_web_faktury.py`; tu sprawdzamy to, co
 dołożyła: akcje zależne od toru księgowego i od stanu faktury.

MUTACJA-DOWOD: w `trasy/faktury_zakup.py::zadekretuj` usunięcie
wiersza `if not termin.strip: raise HTTPException` → czerwony
`test_zadekretuj_wymaga_wszystkich_pol_bez_wartosci_domyslnych` (dekret
powstaje z terminem, którego nikt nie podał); po cofnięciu zielono.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

import eliczydlo
from eliczydlo.klienci import polecenia
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN
from eliczydlo.kursy import nbp
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.ksiegi import osoba
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.ksef.zbiorcze import WynikZbiorczych
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.worker import petla
from tests.conftest import kontekst_testowy, oznacz_profil_vat
from tests.web import dane_testowe
from tests.web.dane_faktur import TOKEN, liczba, wiersz, wiersze, wstaw_fakture_zakupu
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
JDG = pytest.mark.parametrize("forma_prawna", ["jdg"])
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


def _podstawa(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token}


def _zasiej_zakup(baza, **zmiany) -> int:
    return wstaw_fakture_zakupu(baza, **zmiany)


_NAMESPACE_FA3 = "http://crd.gov.pl/wzor/2025/06/25/13775/"  # jak `faktury.fa3._NS_MAIN`


def _zapisz_xml_zakupu(ustawienia, baza, faktura_id: int = 1) -> Path:
    """Plik FA(3) zakupu z KSeF pod ścieżką absolutną w katalogu danych, jak zapisuje `ksef pull`. Program czyta z
    niego P_16 i bez pliku odmawia zapisu (`faktury.zakup_bez_xml`). P_16 = 2: dostawca nie jest na metodzie kasowej,
    więc zakup księguje się jak dotąd. Zwraca ścieżkę zapisaną w `faktura_zakupu.sciezka_xml`."""
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "koszty"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka = katalog / f"zakup-{faktura_id}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NAMESPACE_FA3}">'
        "<Fa><Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    baza.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    baza.commit()
    return sciezka


def _zasiej_zakup_z_dowodem(ustawienia, baza, waluta: str = "PLN") -> None:
    """Dekretacja wymaga okresu obrotowego, planu kont i dowodu w rejestrze
    dokumentów (`dokument`) oraz pliku XML zakupu z KSeF (P_16)."""
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(baza, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(baza, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    wstaw_fakture_zakupu(baza, waluta=waluta)
    sciezka = _zapisz_xml_zakupu(ustawienia, baza)
    baza.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('faktura_zakupu', 'FV/ZAKUP/1', ?, 'ksef', 'faktura_zakupu', 1)",
        (str(sciezka),),
    )
    baza.commit()


def _zasiej_zakup_w_kpir(ustawienia, baza) -> None:
    """Księgowanie do KPiR wymaga remanentu początkowego roku (pozycja nr 1) i pliku XML zakupu z KSeF (P_16)."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza)
    wstaw_fakture_zakupu(baza)
    _zapisz_xml_zakupu(ustawienia, baza)


def _ustaw_kpir(ustawienia, kpir: dict[str, Any]) -> None:
    """Ustawia `[kpir]` podmiotu: w pamięci dla wywołań usług w tym teście, w `config.toml` dla strony i trasy.
    Główna firma czyta `config.toml` przy każdym żądaniu (`cfg_podmiotu`), więc sama zmiana `dane_surowe`
    do strony nie dociera."""
    ustawienia.cfg.dane_surowe["kpir"] = kpir
    sciezka = ustawienia.cfg.plik_config
    tekst = sciezka.read_text(encoding="utf-8")
    assert "\n[kpir]\n" not in tekst, "szablon podmiotu nie ma jeszcze sekcji [kpir]"
    linie = "".join(f"{klucz} = {json.dumps(wartosc)}\n" for klucz, wartosc in kpir.items())
    sciezka.write_text(f"{tekst}\n[kpir]\n{linie}", encoding="utf-8")


@DWA_TORY
def test_szczegoly_pokazuja_akcje_wlasciwe_dla_toru_i_stanu(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    _zasiej_zakup(baza_ksiegowa)
    odp = klient.get("/faktury-zakup/1?rok=2026")
    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "Nie księguję tej faktury" in tekst and "Pobierz XML" in tekst
    if forma_prawna == "jdg":
        assert "Zaksięguj do KPiR" in tekst and "Zadekretuj" not in tekst
    else:
        assert "Zadekretuj" in tekst and "Zaksięguj do KPiR" not in tekst


@DWA_TORY
def test_kwarantanna_xsd_nie_ma_ksiegowania_ani_pominiecia_bez_decyzji(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    _zasiej_zakup(baza_ksiegowa, status_xsd="blad")
    tekst = tekst_widoczny(klient.get("/faktury-zakup/1?rok=2026").text)
    assert "Zaksięguj do KPiR" not in tekst and "Zadekretuj" not in tekst
    assert "kwarantanna" in tekst


@JDG
def test_kwarantanna_xsd_nie_ksieguje_do_kpir_przez_post(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Ręczny POST księgowania faktury w kwarantannie (status_walidacji_xsd='blad') odmawia przed zapisem:
    bez wpisu KPiR, bez wiersza rejestru VAT i bez zmiany statusu księgowania."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'blad' WHERE id = 1")
    baza_ksiegowa.commit()
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji))

    assert odp.status_code == 400 and "walidacji XSD" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("niezaksiegowana",)


@SPOLKA
def test_kwarantanna_xsd_nie_zadekretuje_przez_zadanie(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Dekretacja faktury w kwarantannie: strona przyjmuje zlecenie (poprawne pola), a zadanie kończy się
    błędem bez dekretu i bez wiersza rejestru VAT."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'blad' WHERE id = 1")
    baza_ksiegowa.commit()

    assert klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji)).status_code == 200
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "walidacji XSD" in zadanie.wynik["blad"]
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0


def test_nieznana_faktura_to_404(klient, csrf_sesji):
    assert klient.get("/faktury-zakup/999?rok=2026").status_code == 404


def _przelacz_srodowisko(klient, csrf: str, ustawienia) -> str:
    """Zmienia środowisko KSeF sesji na inne niż domyślne z configu, tą samą drogą co użytkownik (potwierdzenie
    w `/ustawienia`). Zwraca nazwę nowego środowiska."""
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    odp = klient.post(
        "/ustawienia/srodowisko-ksef",
        data={
            "csrf": csrf,
            "token_operacji": "token-srodowisko-0123456789abcdef",
            "nowe": inne,
            "potwierdzenie": f"ZMIEN NA {inne.upper()}",
        },
    )
    assert odp.status_code == 200 and f"{domyslne.upper()} → {inne.upper()}" in odp.text, odp.text
    return inne


@DWA_TORY
def test_formularz_kpir_bez_reguly_nie_zaznacza_zadnego_wyboru(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    """C250#10: bez reguły zakupu formularz KPiR nie zaznacza kolumny kosztu, prawa do odliczenia ani
    'nie' przy środku trwałym. Dawniej: kolumna 15, pełne odliczenie i 'nie' były zaznaczone z góry, więc
    klik bez czytania odliczał 100 % VAT."""
    if forma_prawna != "jdg":
        pytest.skip("formularz KPiR jest tylko w torze JDG")
    _zasiej_zakup(baza_ksiegowa)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert re.findall(r'name="(kolumna_kosztu|odliczenie|srodek_trwaly)" value="[^"]*" checked', html) == []


@pytest.fixture(autouse=True)
def bez_sprawdzania_zbiorczych(monkeypatch):
    """Pobranie ze strony zleca też `ksef_zbiorcze`. Testy nie ruszają KSeF: atrapa zwraca pusty wynik."""
    monkeypatch.setattr(polecenia, "wykonaj_ksef_zbiorcze", lambda *a, **k: WynikZbiorczych())


@pytest.fixture(autouse=True)
def dzis_przed_terminow_przemieszczen(monkeypatch):
    """Przemieszczenia z datami 2027 r. nie mogą być z przyszłości względem zegara maszyny. Dzisiaj ustawiam na 1.06.2027,
    żeby wynik nie zależał od daty uruchomienia. Test, który pinuje zegar sam, nadpisuje to."""
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 6, 1))


@pokrywa_mutacje("wykonaj_ksef_pull", "wykonaj_ksef_zbiorcze")
@DWA_TORY
def test_pobranie_zleca_pull_ze_srodowiskiem_sesji_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    inne = _przelacz_srodowisko(klient, csrf_sesji, ustawienia)
    dane = {**_podstawa(csrf_sesji), "od_daty": "2026-09-01"}
    pierwszy = klient.post("/faktury-zakup/pobierz", data=dane)
    drugi = klient.post("/faktury-zakup/pobierz", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan ORDER BY id")
    # Sprawdzenie identyfikatorów zbiorczych idzie za pobraniem; ponowne kliknięcie z tym samym tokenem nie dodaje zadania.
    assert [(r, s) for r, s, _ in zadania] == [("ksef_pull", "oczekuje"), ("ksef_zbiorcze", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["srodowisko"] == inne and parametry["od_daty"] == "2026-09-01"
    assert json.loads(zadania[1][2]) == {"srodowisko": inne}


def test_strona_pobrania_dochodzi_do_ostrzezenia_identyfikatorow_zbiorczych(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Pobranie ze strony: odpowiedź niesie oba zadania (pobranie i sprawdzenie identyfikatorów zbiorczych), a przeglądarka
    odpytuje każde z nich osobno. Po obsłużeniu obu zadań ostrzeżenie zbiorczego jest w tym, co dostaje przeglądarka.
    Test pada, gdy odpowiedź niesie tylko pobranie, bo wynik zadania zbiorczego nie ma jak dotrzeć na stronę."""

    def pobranie(cfg, conn, *, kontekst, srodowisko, od_daty=None, client=None):
        return WynikPull(
            srodowisko=srodowisko,
            okno_od=datetime(2026, 9, 1, tzinfo=timezone.utc),
            okno_do=datetime(2026, 10, 1, tzinfo=timezone.utc),
        )

    def zbiorcze(cfg, conn, *, kontekst, srodowisko, client=None):
        wynik = WynikZbiorczych()
        wynik.bledy = ["KSeF odrzucił sprawdzenie: HTTP 403"]
        return wynik

    monkeypatch.setattr(polecenia, "wykonaj_ksef_pull", pobranie)
    monkeypatch.setattr(polecenia, "wykonaj_ksef_zbiorcze", zbiorcze)
    odp = klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji), "od_daty": "2026-09-01"})

    assert odp.status_code == 200, odp.text
    tokeny = list(dict.fromkeys(re.findall(r'/zadania/([^"\'?\s]+)', odp.text)))
    assert len(tokeny) == 2, odp.text
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None
    tekst = " ".join(tekst_widoczny(klient.get(f"/zadania/{token}").text) for token in tokeny)
    assert "OSTRZEŻENIE (identyfikatory zbiorcze): KSeF odrzucił sprawdzenie: HTTP 403" in tekst


def test_pobranie_bez_daty_nie_wysyla_daty_a_zla_data_to_400(klient, csrf_sesji, ustawienia):
    assert klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji), "od_daty": "wczoraj"}).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0
    assert klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji), "od_daty": ""}).status_code == 200
    (parametry,) = wiersz(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert "od_daty" not in json.loads(parametry)


def test_pobranie_bez_tokenu_to_400(klient, csrf_sesji, ustawienia):
    assert klient.post("/faktury-zakup/pobierz", data={"csrf": csrf_sesji, "od_daty": ""}).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_cala_droga_pull_strona_kolejka_worker_i_zdania_wyniku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    wywolania: list[dict] = []

    def adapter(cfg, conn, *, kontekst, srodowisko, od_daty=None, client=None):
        wywolania.append({"srodowisko": srodowisko, "od_daty": od_daty})
        return WynikPull(
            srodowisko=srodowisko,
            okno_od=datetime(2026, 9, 1, tzinfo=timezone.utc),
            okno_do=datetime(2026, 10, 1, tzinfo=timezone.utc),
            nowe=["KSEF-NOWA-1"],
            kwarantanna=["KSEF-ZLA-1"],
            juz_znane_pominiete=3,
        )

    monkeypatch.setattr(polecenia, "wykonaj_ksef_pull", adapter)
    inne = _przelacz_srodowisko(klient, csrf_sesji, ustawienia)
    odp = klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji), "od_daty": "2026-09-01"})
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert wywolania[0]["od_daty"].isoformat() == "2026-09-01"
    assert wywolania[0]["srodowisko"] == inne

    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert "Nowe faktury: 1" in tekst and "Kwarantanna (błąd XSD): 1" in tekst
    assert "NOWA KSEF-NOWA-1" in tekst and "KWARANTANNA KSEF-ZLA-1" in tekst


# --- księgowanie KPiR ---------------------------------------------------


def _dane_zaksiegowania(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "miesiac": "2026-08",
        "kolumna_kosztu": "15",
        "odliczenie": "pelne",
        "proporcja": "",
        "srodek_trwaly": "nie",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zaksieguj_fakture_zakupu")
@JDG
def test_zaksiegowanie_zostawia_wpis_kpir_status_i_dziennik_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    dane = _dane_zaksiegowania(csrf_sesji)

    pierwszy = klient.post("/faktury-zakup/1/zaksieguj", data=dane)
    drugi = klient.post("/faktury-zakup/1/zaksieguj", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed + 1
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("zaksiegowana",)
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja LIKE '%zakup%' OR operacja LIKE '%kpir%'") > 0
    assert "Zaksięgowano jako kpir_wpis" in pierwszy.text
    assert "nic nie zapisano drugi raz" in drugi.text


@JDG
def test_zaksiegowanie_bez_wymaganych_pol_to_400_i_nic_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    for zmiana in (
        {"miesiac": ""},
        {"miesiac": "sierpien"},
        {"kolumna_kosztu": "99"},
        {"odliczenie": ""},
        {"odliczenie": "czesciowe", "podstawa_czesciowego": "art90", "proporcja": ""},
        {"odliczenie": "czesciowe", "podstawa_czesciowego": "art90", "proporcja": "dużo"},
        {"srodek_trwaly": ""},
    ):
        odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, **zmiana))
        assert odp.status_code == 400, (zmiana, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("niezaksiegowana",)


def _zapisz_xml_korekty(ustawienia, baza, faktura_id: int, nr_ksef_oryginalu: str) -> None:
    """Korekta z KSeF: `DaneFaKorygowanej` wskazuje oryginał, a `P_16` = 2 jak przy zwykłym zakupie. Bez tego pliku
    program nie wie, którą fakturę korekta zmienia."""
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "koszty"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka = katalog / f"korekta-{faktura_id}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NAMESPACE_FA3}"><Fa>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    baza.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ?, rodzaj_faktury = 'KOR' WHERE id = ?", (str(sciezka), faktura_id)
    )
    baza.commit()


@JDG
def test_korekta_tylko_vat_przy_zlozonym_jpk_pokazuje_zdanie_na_stronie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Strona: korekta zmieniająca tylko VAT (oryginał z reprezentacji, bez wpisu KPiR) przy złożonym JPK za 2026-09
    dostaje w odpowiedzi księgowania zdanie o tym okresie. Wcześniej opis wyniku gubił tę informację."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = 1")
    baza_ksiegowa.commit()
    rv_model.zasilanie_zakup(baza_ksiegowa, 1, prawo_do_odliczenia="pelne")
    wstaw_fakture_zakupu(
        baza_ksiegowa,
        faktura_id=2,
        nr_ksef="KSEF-ZAKUP-KOR",
        numer="FV/KOR/1",
        netto="-1000.00",
        vat="-230.00",
        brutto="-1230.00",
        data_wystawienia="2026-09-05",
    )
    _zapisz_xml_korekty(ustawienia, baza_ksiegowa, 2, nr_ksef_oryginalu="KSEF-ZAKUP-1")
    baza_ksiegowa.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/faktury-zakup/2/zaksieguj",
        data=_dane_zaksiegowania(csrf_sesji, miesiac="2026-09", przyczyna_korekty="pozostale"),
    )

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "Zaksięgowano korektę tylko w VAT" in tekst
    assert "jpk v7m --okres 2026-09" in tekst
    assert "jpk wyslij --okres 2026-09" in tekst


@JDG
def test_formularz_zaksiegowania_ma_pola_korekty(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Formularz `/zaksieguj` niesie przyczynę korekty zakupu z KSeF i potwierdzenie oryginału spoza programu."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    (zaksieguj,) = re.findall(r'action="/faktury-zakup/1/zaksieguj".*?</form>', html, re.S)
    assert 'name="przyczyna_korekty" value="blad_rachunkowy"' in zaksieguj
    assert 'name="przyczyna_korekty" value="pozostale"' in zaksieguj
    assert 'name="oryginal_spoza_programu" value="tak"' in zaksieguj
    assert "korekta_bledu" not in html


@SPOLKA
def test_formularz_zadekretowania_nie_ma_pol_korekty(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Trasa `/zadekretuj` nie czyta pól korekty kosztu KPiR, więc nie ma ich w jej formularzu."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    (zadekretuj,) = re.findall(r'action="/faktury-zakup/1/zadekretuj".*?</form>', html, re.S)
    assert 'name="przyczyna_korekty"' not in zadekretuj
    assert 'name="oryginal_spoza_programu"' not in zadekretuj


@JDG
def test_oryginal_spoza_programu_na_zwyklym_zakupie_odmawia_bez_wpisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Potwierdzenie oryginału jest tylko dla korekty zakupu z KSeF (`kpir.potwierdzenie_nie_korekta`). Zwykła
    faktura dostaje odmowę z komunikatem (400) i nic nie zapisuje."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    odp = klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, oryginal_spoza_programu="tak")
    )
    assert odp.status_code == 400 and "dotyczy tylko korekty zakupu z KSeF" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("niezaksiegowana",)


@JDG
def test_zaksiegowanie_z_nieznana_przyczyna_korekty_to_400_i_nic_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    odp = klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, przyczyna_korekty="zla")
    )

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed


@JDG
def test_zaksiegowanie_zwyklej_faktury_z_przyczyna_korekty_odmawia_bez_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Przyczyna korekty przy zwykłej fakturze to odmowa usługi (`kpir.przyczyna_bez_korekty`), nie cichy zapis.
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, przyczyna_korekty="pozostale")
    )
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("niezaksiegowana",)


@JDG
def test_proporcja_czesciowa_jest_ulamkiem_z_parsera_domeny(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Faktura: VAT 230,00 zł, proporcja 86 %. Ręcznie: K_43 = 230,00 × 0,86 = 197,80 zł. VAT nieodliczony
    230,00 − 197,80 = 32,20 zł wchodzi do kosztu razem z netto 1000,00 zł: koszt w kol. 15 = 1032,20 zł."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(
            csrf_sesji, odliczenie="czesciowe", podstawa_czesciowego="art90", proporcja="86%"
        )
    )
    assert odp.status_code == 200, odp.text
    (k_43,) = wiersz(ustawienia, "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1")
    assert Decimal(k_43) == Decimal("197.80")
    (koszt,) = wiersz(
        ustawienia,
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = 1",
    )
    assert Decimal(koszt) == Decimal("1032.20")


@JDG
def test_proporcja_0_5_z_przecinkiem_daje_te_sama_kwote_co_50_procent(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """`0,5` w polu strony to 50 %, tak jak w oknie i w CLI z kropką. Zapisany wiersz ma ten sam
    ułamek, a K_43 jest ręcznie policzonym VAT-em razy 0,5."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(
            csrf_sesji, odliczenie="czesciowe", podstawa_czesciowego="art90", proporcja="0,5"
        )
    )
    assert odp.status_code == 200, odp.text
    (proporcja,) = wiersz(ustawienia, "SELECT proporcja_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1")
    assert Decimal(proporcja) == Decimal("0.5")
    (vat,) = wiersz(ustawienia, "SELECT vat FROM faktura_zakupu WHERE id = 1")
    (k_43,) = wiersz(ustawienia, "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1")
    assert Decimal(k_43) == (Decimal(vat) * Decimal("0.5")).quantize(Decimal("0.01"))


@JDG
def test_zaksiegowanie_leasingu_samochodu_daje_koszt_po_limicie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Faktura 1000 zł netto + 230 zł VAT, odliczenie brak: koszt 1230 zł. Samochód 200 000 zł, lit. b
    # (150 000 zł), spłata wartości 400 zł: poza kosztem 400 × 0,25 = 100 zł, w KPiR 1130 zł.
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    limit = {
        "leasing_wartosc_samochodu": "200000",
        "leasing_kategoria": "b",
        "leasing_czesc_objeta_limitem": "400",
    }
    odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, odliczenie="brak", **limit))
    assert odp.status_code == 200, odp.text
    # Wpis 1 to remanent początkowy; wpis faktury ma zrodlo_typ = 'faktura_zakupu'.
    (koszt,) = wiersz(
        ustawienia, "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    )
    assert Decimal(koszt) == Decimal("1130.00")


@JDG
def test_leasing_samochodu_niepelne_pola_to_400_i_nic_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    odp = klient.post(
        "/faktury-zakup/1/zaksieguj",
        data=_dane_zaksiegowania(csrf_sesji, leasing_wartosc_samochodu="200000"),
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed


@JDG
def test_ponowne_zaksiegowanie_tej_samej_faktury_to_odmowa_uslugi(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    assert klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji)).status_code == 200
    po_pierwszym = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    odp = klient.post(
        "/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, token_operacji="token-inny-0123456789abcdef")
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == po_pierwszym


@JDG
def test_zaksiegowanie_po_odmowie_miesiaca_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Miesiąc przed wystawieniem (5.08.2026) to odmowa usługi w transakcji, przed zapisem wpisu KPiR. Odmowa zwalnia
    token, więc poprawiony miesiąc tym samym formularzem księguje fakturę raz."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    odmowa = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, miesiac="2026-07"))

    assert odmowa.status_code == 400, odmowa.text
    assert "nie może wejść do KPiR przed wystawieniem" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed

    poprawka = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji))
    assert poprawka.status_code == 200, poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'") == 1


@SPOLKA
def test_spolka_nie_ma_ksiegowania_do_kpir(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    _zasiej_zakup(baza_ksiegowa)
    assert klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji)).status_code == 404
    assert wiersz(ustawienia, "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1") == ("niezaksiegowana",)


# --- faktura zagraniczna spoza KSeF (import usług) -----------------------


def _dane_zagraniczne(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "numer_faktury": "DA-0001",
        "nazwa_dostawcy": "Dostawca Alfa Ireland, Limited",
        "kraj_dostawcy": "IE",
        "nr_vat_dostawcy": "IE1234567FA",
        "adres_dostawcy": "Testowa 1, Dublin",
        "data_wystawienia": "2026-09-08",
        "data_wykonania": "2026-09-08",
        "data_zaplaty": "2026-09-08",
        "waluta": "EUR",
        "kwota_netto": "180,00",
        "kwota_vat": "",
        "stawka_vat": "23",
        "kurs_nbp": "4,3100",
        "tabela_nbp": "173/A/NBP/2026",
        "kurs_vat": "4,3100",
        "tabela_vat": "173/A/NBP/2026",
        "usluga_zwolniona": "",
        "potwierdzam_art_28b": "tak",
        "vat_do_kosztow": "",
        "kolumna_kosztu": "15",
        "odliczenie": "pelne",
        "opis": "",
    }
    dane.update(zmiany)
    return dane


def _zmien_baze(ustawienia, sql: str, parametry: tuple[Any, ...] = ()) -> None:
    """Zmiana w bazie podmiotu piaskownicy (świeże połączenie, zatwierdzone)."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute(sql, parametry)
        conn.commit()
    finally:
        conn.close()


@pokrywa_mutacje("dodaj_zakup_zagraniczny")
@JDG
def test_faktura_zagraniczna_zostawia_koszt_w_zlotych_i_vat_po_obu_stronach_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    dane = _dane_zagraniczne(csrf_sesji)

    pierwszy = klient.post("/faktury-zakup/zagraniczna", data=dane)
    drugi = klient.post("/faktury-zakup/zagraniczna", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert "K_29/K_30" in pierwszy.text and "775.80" in pierwszy.text
    assert "Koszt w KPiR: 775.80 zł." in pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 1
    assert wiersz(ustawienia, "SELECT k_29, k_30 FROM rejestr_vat_import_uslug") == ("775.80", "178.43")
    assert wiersz(ustawienia, "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = 'DA-0001'") == (
        "775.80",
        "178.43",
    )


@JDG
def test_dostawa_towaru_art17_z_tego_samego_formularza_daje_k_31_k_32_i_k_42_k_43(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """10 000 zł netto × 23 % = 2 300 zł: należny w K_32 po stronie sprzedaży i naliczony w K_43 po stronie zakupu."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    # Dostawa z art. 17 ust. 1 pkt 5 wymaga nabywcy czynnego podatnika VAT.
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    dane = _dane_zagraniczne(
        csrf_sesji,
        numer_faktury="DE-0001",
        nazwa_dostawcy="Dostawca Rhein GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05",
        data_zaplaty="2026-10-20",
        waluta="PLN",
        kwota_netto="10000,00",
        kurs_nbp="",
        tabela_nbp="",
        kurs_vat="",
        tabela_vat="",
        towar_art17="tak",
        stawka_vat="23",
        oswiadczenie_art17="tak",
    )

    odp = klient.post("/faktury-zakup/zagraniczna", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == ("10000.00", "2300.00")
    assert wiersz(ustawienia, "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = 'DE-0001'") == (
        "10000.00",
        "2300.00",
    )


@JDG
def test_faktura_zagraniczna_bez_wyboru_odliczenia_to_odmowa_i_brak_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Brak wyboru odliczenia odmawia tylko u czynnego podatnika. Nieczynny nie odlicza VAT wcale (art. 88 ust. 4),
    więc pusty wybór jest dla niego poprawny: scena ustawia czynnego, żeby odmowa się wykonała."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, odliczenie=""))

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 0


def _zamknij_miesiac(ustawienia, okres: str) -> None:
    """Zamknięcie miesiąca KPiR na świeżym połączeniu, tak jak `_zmien_baze`."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        kpir_zamkniecie.zamknij_miesiac(conn, okres)
        conn.commit()
    finally:
        conn.close()


@JDG
def test_dostawa_art17_bez_kolumny_kosztu_odmawia_i_nic_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Dostawa towaru z art. 17 bez kolumny kosztu: strona odmawia (400) przed zapisem faktury. Kolumna 15 jest
    tylko dla importu usług, więc pusty wybór nie przechodzi po cichu."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post(
        "/faktury-zakup/zagraniczna",
        data=_dane_zagraniczne(csrf_sesji, towar_art17="tak", oswiadczenie_art17="tak", kolumna_kosztu=""),
    )

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 0


@JDG
def test_odliczenie_w_zamknietym_miesiacu_wymaga_pola_potwierdzenia_na_stronie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Import 180 EUR x 4,31 = 775,80 zł netto z 8.09.2026, VAT 23 % = 178,43 zł (ręcznie). Pełne odliczenie, potem
    zamknięty wrzesień. Zmiana na „brak” w innym miesiącu niż import wymaga rodzaju zmiany. Bez pola potwierdzenia
    strona odmawia i rejestr zostaje. Z polem („tak”) rejestr VAT przechodzi na „brak”, a koszt 178,43 zł idzie do
    dziennika, nie do KPiR."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zamknij_miesiac(ustawienia, "2026-09")
    zmiana = {"faktura_id": "1", "odliczenie": "brak", "rodzaj": "poprawa-bledu"}

    bez_pola = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={**_podstawa(csrf_sesji, "token-zamkniety-bez-pola"), **zmiana},
    )

    assert bez_pola.status_code == 400, bez_pola.text
    assert "zaznacz pole potwierdzenia" in bez_pola.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup") == ("pelne",)

    z_polem = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={**_podstawa(csrf_sesji, "token-zamkniety-z-polem"), **zmiana, "koszt_poza_programem": "tak"},
    )

    assert z_polem.status_code == 200, z_polem.text
    assert "178.43 zł" in z_polem.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup") == ("brak",)
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'") == 0
    assert wiersz(
        ustawienia,
        "SELECT json_extract(dane_po, '$.kwota_vat') FROM dziennik_zdarzen "
        "WHERE operacja = 'korekta_kosztu_vat_poza_programem'",
    ) == ("-178.43",)


@pokrywa_mutacje("ustaw_odliczenie_zakupu_zagranicznego")
@JDG
def test_odliczenie_importu_dopisane_do_faktury_sprzed_migracji_odblokowuje_jpk(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    # Faktura sprzed migracji 0216: prawo puste, więc JPK za jej okres odmawia.
    _zmien_baze(ustawienia, "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL WHERE zrodlo = 'poza_ksef'")

    odp = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={**_podstawa(csrf_sesji, "token-odliczenie-importu-1"), "faktura_id": "1", "odliczenie": "brak"},
    )

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = 1") == ("brak",)
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == ("brak", None, None)


@pokrywa_mutacje("ustaw_odliczenie_zakupu_zagranicznego")
@JDG
def test_odliczenie_importu_faktury_sprzed_0144_daje_k42_k43_jak_dawny_wiersz(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    # Faktura sprzed migracji 0144 nie ma dnia obowiązku ani podstawy VAT w PLN: rok bierze się z okresu
    # wiersza rejestru, a K_42/K_43 z wiersza sprzedaży importu (775,80 zł i 178,43 zł jak przy zapisie).
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zmien_baze(
        ustawienia,
        "UPDATE faktura_zakupu SET data_obowiazku = NULL, kurs_vat = NULL, tabela_vat = NULL, "
        "netto_vat_pln = NULL, usluga_zwolniona = NULL, prawo_do_odliczenia_importu = NULL "
        "WHERE zrodlo = 'poza_ksef'",
    )

    odp = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={**_podstawa(csrf_sesji, "token-odliczenie-importu-3"), "faktura_id": "1", "odliczenie": "pelne"},
    )

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == (
        "pelne",
        "775.80",
        "178.43",
    )


@JDG
def test_odliczenie_importu_pusty_wybor_to_odmowa(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Faktura spoza KSeF z importem: netto 775,80 zł, VAT 23 % = 178,43 zł, prawo zapisane jako „pełne”. Po
    migracji 0216 prawo jest puste. Pusty wybór ma być odmową z listą wyborów, a nie zgadnięciem, i nie zmienia
    rejestru VAT (K_42, K_43)."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zmien_baze(ustawienia, "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL WHERE zrodlo = 'poza_ksef'")
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == ("pelne", "775.80", "178.43")

    odp = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={**_podstawa(csrf_sesji, "token-odliczenie-importu-2"), "faktura_id": "1", "odliczenie": ""},
    )

    assert odp.status_code == 400, odp.text
    assert "Wybierz prawo do odliczenia VAT" in odp.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = 1") == (None,)
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == ("pelne", "775.80", "178.43")


@JDG
def test_faktura_zagraniczna_bez_kursu_to_odmowa_i_brak_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, kurs_nbp="", tabela_nbp=""))

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 0


@JDG
def test_faktura_zagraniczna_niezaplacona_zapisuje_pusta_zaplate_i_obowiazek_z_wykonania(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Znacznik „niezapłacona” bez daty: w bazie data zapłaty NULL, obowiązek VAT z wykonania usługi (art. 19a ust. 1).
    # Ręcznie: 180,00 EUR × 4,3100 = 775,80 zł koszt; VAT importu 23 % = 178,43 zł, okres VAT 2026-09.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post(
        "/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, data_zaplaty="", niezaplacona="tak")
    )

    assert odp.status_code == 200, odp.text
    assert "775.80" in odp.text
    assert wiersz(
        ustawienia, "SELECT data_zaplaty, data_obowiazku, podatek_import_pln FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'"
    ) == (None, "2026-09-08", "178.43")


@JDG
def test_faktura_zagraniczna_bez_daty_i_znacznika_to_400_i_brak_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, data_zaplaty=""))

    assert odp.status_code == 400, odp.text
    assert "niezapłacona" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu") == 0


@JDG
def test_faktura_zagraniczna_z_data_i_znacznikiem_naraz_to_400_i_brak_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odp = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, niezaplacona="tak"))

    assert odp.status_code == 400, odp.text
    assert "nie oba naraz" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu") == 0


@JDG
def test_odliczenie_importu_przekazuje_proporcje_szacunkowa_od_czlowieka(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    """Strona przekazuje proporcję szacunkową z pola formularza do usługi, tak samo jak CLI i okno.
    Przed poprawką formularz jej nie miał, więc usługa dostawała `None` i nie było jak wybrać art. 90 ust. 8."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    wywolania: list[dict] = []
    monkeypatch.setattr(
        klienci_polecenia,
        "ustaw_odliczenie_zakupu_zagranicznego",
        lambda *_args, **kwargs: wywolania.append(kwargs),
    )
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    odp = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={
            **_podstawa(csrf_sesji, "token-proporcja-szacunkowa-1"),
            "faktura_id": "1",
            "odliczenie": "proporcja-art90",
            "proporcja_szacunkowa": "0,6",
        },
    )

    assert odp.status_code == 200, odp.text
    assert [w["proporcja_szacunkowa"] for w in wywolania] == ["0,6"]


@SPOLKA
def test_spolka_nie_ma_faktury_zagranicznej(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 404
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 0


# --- dokument wewnętrzny VAT (art. 7 ust. 2, art. 8 ust. 2) -------------


def _dane_wewnetrzne(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "rodzaj": "przekazanie",
        "data_zdarzenia": "2026-12-10",
        "nazwa_odbiorcy": "Anna Nowak",
        "wartosc": "500,00",
        "stawka": "23",
        "ilosc": "",
        "odliczenie": "tak",
        "ewidencja": "",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zapisz_dokument_wewnetrzny")
@JDG
def test_dokument_wewnetrzny_towar_500_zl_daje_k19_500_k20_115_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane = _dane_wewnetrzne(csrf_sesji)

    pierwszy = klient.post("/faktury-zakup/dokument-wewnetrzny", data=dane)
    drugi = klient.post("/faktury-zakup/dokument-wewnetrzny", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert "WEW/2026/0001" in pierwszy.text and "VAT należny 115.00 zł" in pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny") == 1
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny") == ("500.00", "115.00")


@JDG
def test_dokument_wewnetrzny_prezent_15_zl_poza_ewidencja_nie_rodzi_vat(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane = _dane_wewnetrzne(
        csrf_sesji, rodzaj="prezent", wartosc="15,00", ilosc="1", ewidencja="nie"
    )

    odp = klient.post("/faktury-zakup/dokument-wewnetrzny", data=dane)

    assert odp.status_code == 200, odp.text
    assert "VAT należny nie powstaje" in odp.text
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny") == (None, None)


@JDG
def test_dokument_wewnetrzny_bez_wyboru_odliczenia_to_odmowa_i_brak_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    odp = klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji, odliczenie=""))

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny") == 0


@SPOLKA
def test_dokument_wewnetrzny_dziala_tez_dla_spolki(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    dane = _dane_wewnetrzne(csrf_sesji, rodzaj="usluga", wartosc="200,00", odliczenie="")

    odp = klient.post("/faktury-zakup/dokument-wewnetrzny", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny") == ("200.00", "46.00")


@pokrywa_mutacje("anuluj_dokument_wewnetrzny")
@JDG
def test_anulowanie_wewnetrznego_po_numerze_z_potwierdzeniem_zostawia_slad(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji))
    dane = {
        **_podstawa(csrf_sesji),
        "dowod": "WEW/2026/0001",
        "powod": "pomyłka przy wpisie",
        "potwierdzenie": "ANULUJ WEW/2026/0001",
    }

    odp = klient.post("/faktury-zakup/dokument-wewnetrzny/anuluj", data=dane)

    assert odp.status_code == 200, odp.text
    assert "Anulowano WEW/2026/0001" in odp.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_wewnetrzny") == ("pomyłka przy wpisie",)
    assert liczba(
        ustawienia,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.anulowanie'",
    ) == 1


@JDG
def test_anulowanie_wewnetrznego_bez_potwierdzenia_nic_nie_zmienia(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji))
    dane = {
        **_podstawa(csrf_sesji),
        "dowod": "WEW/2026/0001",
        "powod": "pomyłka przy wpisie",
        "potwierdzenie": "WEW/2026/0001",
    }

    odp = klient.post("/faktury-zakup/dokument-wewnetrzny/anuluj", data=dane)

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny WHERE anulowany_powod IS NULL") == 1


# --- przemieszczenie towaru i magazyn call-off (art. 11, 13, 13h-13l) ----------


def _dane_przemieszczenia(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "rodzaj": "wdt",
        "data": "2027-03-15",
        "kraj": "DE",
        "nr_vat_ue": "DE123456789",
        "wartosc": "20000,00",
        "stawka": "",
        "odliczenie": "",
        "punkt": "",
        "data_powrotu": "",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zapisz_przemieszczenie")
@JDG
def test_przemieszczenie_wdt_20000_zl_daje_k21_i_wiersz_jpk(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    oznacz_profil_vat(baza_ksiegowa)
    odp = klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji))

    assert odp.status_code == 200, odp.text
    assert "WEW/2027/0001" in odp.text
    assert wiersz(ustawienia, "SELECT rodzaj, k_21 FROM rejestr_vat_przemieszczenie") == ("wdt", "20000.00")


@pokrywa_mutacje("zapisz_przemieszczenie")
@JDG
def test_przemieszczenie_wnt_bez_odliczenia_jest_odmowa_i_brak_zapisu(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    oznacz_profil_vat(baza_ksiegowa)
    dane = _dane_przemieszczenia(csrf_sesji, rodzaj="wnt", stawka="23", odliczenie="", wartosc="10000,00")

    odp = klient.post("/faktury-zakup/przemieszczenie", data=dane)

    assert odp.status_code == 400, odp.text
    # Odmowa ma wynikać z braku prawa do odliczenia, a nie z daty: 2027-03-15 mieści się przed datą z fikstury.
    assert "Podaj, czy przysługuje prawo do odliczenia VAT z tego WNT" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0


@pokrywa_mutacje("zapisz_przemieszczenie")
@JDG
def test_przemieszczenie_wnt_czesciowe_z_proporcja_zapisuje_k_43_1380(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """WNT 10 000,00 zł × 23 % = 2 300,00 zł; proporcja 0,6 daje K_43 = 1 380,00 zł."""
    oznacz_profil_vat(baza_ksiegowa)
    dane = _dane_przemieszczenia(csrf_sesji, rodzaj="wnt", stawka="23", odliczenie="czesciowe", wartosc="10000,00")
    dane["proporcja"] = "0,6"

    odp = klient.post("/faktury-zakup/przemieszczenie", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT k_24, k_43, proporcja_odliczenia FROM rejestr_vat_przemieszczenie") == (
        "2300.00",
        "1380.00",
        "0.6",
    )


@pokrywa_mutacje("zapisz_przemieszczenie")
@JDG
def test_przemieszczenie_naprawa_bez_wdt_ma_powod_i_brak_kwot(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    oznacz_profil_vat(baza_ksiegowa)
    # Powrót 2027-05-20 jest w przeszłości względem dzisiaj ustawionego w teście, nie względem zegara maszyny.
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    dane = _dane_przemieszczenia(
        csrf_sesji, rodzaj="wylaczenie", kraj="DE", nr_vat_ue="", wartosc="3000,00", punkt="6", data_powrotu="2027-05-20"
    )
    dane |= {"opis": "Maszyna do naprawy", "ilosc": "1 szt."}

    odp = klient.post("/faktury-zakup/przemieszczenie", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT rodzaj, k_21, data_powrotu FROM rejestr_vat_przemieszczenie") == (
        "wylaczenie",
        None,
        "2027-05-20",
    )


@pokrywa_mutacje("zapisz_call_off", "przejecie_call_off", "rozlicz_call_off")
@JDG
def test_call_off_zapis_przejecie_i_rozliczenie_po_terminie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    oznacz_profil_vat(baza_ksiegowa)
    # Rozliczenie z 11.01.2028 jest w przyszłości względem zegara maszyny, więc dzisiaj ustawiam na 1.06.2028.
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    dane = {
        **_podstawa(csrf_sesji, "token-call-off-dodaj-0123456789"),
        "nazwa_nabywcy": "Muster GmbH",
        "nr_vat_nabywcy": "DE987654321",
        "nr_vat_wlasny": "DE123456789",
        "data_wysylki": "2027-01-10",
        "data_wprowadzenia": "2027-01-10",
        "wartosc": "15000,00",
        "adres_magazynu": "Lagerstrasse 1, 10115 Berlin",
        "opis": "pompy hydrauliczne",
        "ilosc": "120 sztuk",
    }
    zapis = klient.post("/faktury-zakup/call-off", data=dane)
    assert zapis.status_code == 200, zapis.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off") == 1

    # Każda operacja ma własny token, bo ten sam token daje powtórkę (`operacje.jednorazowo`).
    # Przejęcie po terminie (11.01.2028 > 10.01.2028) jest odmową, a rozliczenie po terminie daje WDT z art. 13 ust. 3.
    odmowa = klient.post(
        "/faktury-zakup/call-off/przejecie",
        data={**_podstawa(csrf_sesji, "token-call-off-przejecie-0123"), "call_off_id": "1", "data": "2028-01-11"},
    )
    assert odmowa.status_code == 400, odmowa.text

    rozliczenie = klient.post(
        "/faktury-zakup/call-off/rozlicz",
        data={**_podstawa(csrf_sesji, "token-call-off-rozlicz-0123"), "call_off_id": "1", "na_dzien": "2028-01-11"},
    )
    assert rozliczenie.status_code == 200, rozliczenie.text
    assert "WEW/2028/0001" in rozliczenie.text
    assert wiersz(ustawienia, "SELECT rodzaj, data_przemieszczenia FROM rejestr_vat_przemieszczenie") == (
        "wdt",
        "2028-01-11",
    )


def _zapisz_call_off_na_stronie(klient, csrf_sesji, token: str):
    return klient.post(
        "/faktury-zakup/call-off",
        data={
            **_podstawa(csrf_sesji, token),
            "nazwa_nabywcy": "Muster GmbH",
            "nr_vat_nabywcy": "DE987654321",
            "nr_vat_wlasny": "DE123456789",
            "data_wysylki": "2027-01-10",
            "data_wprowadzenia": "2027-01-10",
            "wartosc": "15000,00",
            "adres_magazynu": "Lagerstrasse 1, 10115 Berlin",
            "opis": "pompy hydrauliczne",
            "ilosc": "120 sztuk",
        },
    )


@pokrywa_mutacje("powrot_call_off")
@JDG
def test_call_off_powrot_zapisuje_zdarzenie_bez_wdt_i_odmawia_po_terminie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    # Powroty z 2027 r. nie mogą wyprzedzać dnia programu: zegar ustawiony po nich, jak przy ustaniu.
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-powrot").status_code == 200

    # Powrót po terminie (11.01.2028 > 10.01.2028) to odmowa, a zdarzenie nie zostaje zapisane.
    po_terminie = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={**_podstawa(csrf_sesji, "token-call-off-powrot-po"), "call_off_id": "1", "data": "2028-01-11"},
    )
    assert po_terminie.status_code == 400, po_terminie.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off_zdarzenie") == 0

    # Numer wysyłki z literą jest odmową przed operacją, nie błędem programu.
    zly_numer = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={**_podstawa(csrf_sesji, "token-call-off-powrot-numer"), "call_off_id": "1.", "data": "2027-08-15"},
    )
    assert zly_numer.status_code == 400 and "liczbę" in zly_numer.text, zly_numer.text

    powrot = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={**_podstawa(csrf_sesji, "token-call-off-powrot-0123"), "call_off_id": "1", "data": "2027-08-15"},
    )
    assert powrot.status_code == 200, powrot.text
    assert wiersz(ustawienia, "SELECT rodzaj, data FROM rejestr_vat_call_off_zdarzenie") == ("powrot", "2027-08-15")
    # Powrót towaru to ewidencja, nie WDT: nic nie trafia do rejestru przemieszczeń.
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0


@pokrywa_mutacje("ustanie_call_off")
@JDG
def test_call_off_ustanie_daje_wdt_dnia_zdarzenia_i_odrzuca_nieznany_powod(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    oznacz_profil_vat(baza_ksiegowa)
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-ustanie").status_code == 200

    nieznany = klient.post(
        "/faktury-zakup/call-off/ustanie",
        data={
            **_podstawa(csrf_sesji, "token-call-off-ustanie-zle"),
            "call_off_id": "1", "data": "2027-09-01", "powod": "inny",
        },
    )
    assert nieznany.status_code == 400, nieznany.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0

    ustanie = klient.post(
        "/faktury-zakup/call-off/ustanie",
        data={
            **_podstawa(csrf_sesji, "token-call-off-ustanie-0123"),
            "call_off_id": "1", "data": "2027-09-01", "powod": "utrata",
        },
    )
    assert ustanie.status_code == 200, ustanie.text
    assert "WEW/2027/0001" in ustanie.text
    assert wiersz(ustawienia, "SELECT rodzaj, data_przemieszczenia, k_21 FROM rejestr_vat_przemieszczenie") == (
        "wdt",
        "2027-09-01",
        "15000.00",
    )


@JDG
def test_call_off_powrot_czesciowy_zostawia_reszte_wysylki_otwarta(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-powrot-czesc").status_code == 200

    # Częściowy powrót 4 000 zł z 15 000 zł: zapisuje się kwota z pola, bez WDT.
    czesc = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={
            **_podstawa(csrf_sesji, "token-call-off-powrot-czesc"),
            "call_off_id": "1", "data": "2027-08-15", "wartosc": "4000,00",
        },
    )
    assert czesc.status_code == 200, czesc.text
    assert wiersz(ustawienia, "SELECT rodzaj, data, wartosc FROM rejestr_vat_call_off_zdarzenie") == (
        "powrot",
        "2027-08-15",
        "4000.00",
    )
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0

    # Pole puste to cała pozostała wartość: 11 000 zł zamyka wysyłkę.
    reszta = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={**_podstawa(csrf_sesji, "token-call-off-powrot-reszta"), "call_off_id": "1", "data": "2027-08-15"},
    )
    assert reszta.status_code == 200, reszta.text
    assert wiersz(ustawienia, "SELECT wartosc FROM rejestr_vat_call_off_zdarzenie ORDER BY id DESC LIMIT 1") == (
        "11000.00",
    )


@JDG
def test_call_off_ustanie_czesciowe_daje_wdt_tylko_za_czesc(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-ustanie-czesc").status_code == 200

    czesc = klient.post(
        "/faktury-zakup/call-off/ustanie",
        data={
            **_podstawa(csrf_sesji, "token-call-off-ustanie-czesc"),
            "call_off_id": "1", "data": "2027-09-01", "powod": "utrata", "wartosc": "1000,00",
        },
    )
    assert czesc.status_code == 200, czesc.text
    # WDT tylko za utracone 1 000 zł; reszta 14 000 zł zostaje w wysyłce i nie jest WDT.
    assert wiersz(ustawienia, "SELECT rodzaj, data_przemieszczenia, k_21 FROM rejestr_vat_przemieszczenie") == (
        "wdt",
        "2027-09-01",
        "1000.00",
    )


@JDG
def test_strona_pokazuje_opisy_punktow_z_ustawy_i_liste_otwartych_wysylek(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Wysyłka call-off wymaga statusu czynnego VAT (`_wymagaj_czynnego_vat`), więc firma czynna musi mieć profil.
    oznacz_profil_vat(baza_ksiegowa)
    # Etykiety punktów art. 13 ust. 4 idą z jednego źródła (`OPISY_PUNKTOW_WYLACZEN`), tak jak w oknie.
    strona = tekst_widoczny(klient.get("/faktury-zakup?rok=2026").text)
    for _kod, opis in OPISY_PUNKTOW_WYLACZEN:
        assert opis in strona
    assert "wysyłka do zaprojektowania albo wykonania" not in strona
    assert "naprawa, przeróbka, wymiana" not in strona
    assert "Brak otwartych wysyłek call-off." in strona

    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-lista-strona").status_code == 200
    strona = tekst_widoczny(klient.get("/faktury-zakup?rok=2026").text)
    assert "Muster GmbH DE987654321" in strona
    assert "Brak otwartych wysyłek call-off." not in strona

    # Numer z literą to odmowa przed operacją przy przejęciu i rozliczeniu, a nie błąd programu.
    przejecie = klient.post(
        "/faktury-zakup/call-off/przejecie",
        data={**_podstawa(csrf_sesji, "token-call-off-przejecie-zle"), "call_off_id": "1.", "data": "2027-06-30"},
    )
    assert przejecie.status_code == 400 and "liczbę" in przejecie.text, przejecie.text
    rozliczenie = klient.post(
        "/faktury-zakup/call-off/rozlicz",
        data={**_podstawa(csrf_sesji, "token-call-off-rozlicz-zle"), "call_off_id": "1.", "na_dzien": "2028-01-11"},
    )
    assert rozliczenie.status_code == 400 and "liczbę" in rozliczenie.text, rozliczenie.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0


# --- dekretacja (księgi handlowe) ---------------------------------------


def _dane_dekretu(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "konto_kosztu": "402",
        "termin": "2026-09-04",
        "odliczenie": "pelne",
        "proporcja": "",
        "srodek_trwaly": "nie",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zadekretuj_fakture_zakupu", "zadekretuj_fakture_zakupu_z_formularza")
@SPOLKA
def test_dekretacja_zleca_zadanie_i_worker_zapisuje_dekret_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Strona nie ma sieci: POST zleca rodzaj `faktura_zakup_zadekretuj`, a dekret i rejestr VAT powstają w
    zadaniu. Drugi POST z tym samym tokenem dostaje to samo zadanie, więc dekret jest jeden."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    dane = _dane_dekretu(csrf_sesji)

    pierwszy = klient.post("/faktury-zakup/1/zadekretuj", data=dane)
    drugi = klient.post("/faktury-zakup/1/zadekretuj", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'faktura_zakup_zadekretuj'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 1
    assert "Zadekretowano: dekret" in klient.get(f"/zadania/{TOKEN}").text
    # Ręcznie: netto 1000,00 zł na koncie kosztu 402, VAT 230,00 zł na 222 (prawo pełne); K_42 i K_43 tak samo.
    zapisy = wiersze(ustawienia, "SELECT konto_numer, strona, kwota_grosze FROM zapis")
    assert ("402", "Wn", 100000) in zapisy and ("222", "Wn", 23000) in zapisy, zapisy
    k_42, k_43 = wiersz(ustawienia, "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1")
    assert Decimal(k_42) == Decimal("1000.00") and Decimal(k_43) == Decimal("230.00")
    assert wiersz(ustawienia, "SELECT termin FROM rozrachunek") == ("2026-09-04",)


@SPOLKA
def test_dekretacja_zaliczkowa_zlecana_bez_konta_kosztu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura ZAL nie ma konta kosztu: strona zleca zadanie z kontem zaliczek i bez pola `konto_kosztu`.
    Przed poprawką trasa odmawiała brakiem konta kosztu, więc zlecenie w ogóle nie powstawało.

    Dane fikcyjne: konto zaliczek 221, zaliczki id 7 i 9 wpisane w polu jako „7, 9”."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    dane = _dane_dekretu(csrf_sesji, konto_kosztu="", konto_zaliczek="221", zaliczki="7, 9")

    odpowiedz = klient.post("/faktury-zakup/1/zadekretuj", data=dane)

    assert odpowiedz.status_code == 200, odpowiedz.text
    parametry = json.loads(
        wiersz(
            ustawienia,
            "SELECT parametry FROM kolejka_zadan WHERE rodzaj = 'faktura_zakup_zadekretuj'",
        )[0]
    )
    assert "konto_kosztu" not in parametry
    assert parametry["konto_zaliczek"] == "221"
    assert parametry["zaliczki"] == [7, 9]


@SPOLKA
def test_dekretacja_odmawia_zlych_zaliczek_i_braku_kont_przed_zadaniem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Zaliczka, która nie jest liczbą, i brak obu kont to 400 przed zleceniem: nic nie trafia do kolejki."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)

    zla_zaliczka = klient.post(
        "/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji, zaliczki="7, dziewięć")
    )
    bez_kont = klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji, konto_kosztu=""))

    assert zla_zaliczka.status_code == 400 and "Zaliczki do rozliczenia" in zla_zaliczka.text, zla_zaliczka.text
    assert bez_kont.status_code == 400, bez_kont.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'faktura_zakup_zadekretuj'") == 0


@SPOLKA
def test_zadekretuj_wymaga_wszystkich_pol_bez_wartosci_domyslnych(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Odmowa ma wyjść z TRASY (jej zdanie), nie dopiero z usługi: dowód
    dokumentu jest w bazie, więc usługa przyjęłaby poprawne pola."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    for zmiana, zdanie in (
        ({"konto_kosztu": " "}, "Podaj konto kosztu"),
        ({"termin": ""}, "Podaj termin płatności"),
        ({"termin": "jutro"}, "RRRR-MM-DD"),
        ({"odliczenie": ""}, "Wybierz prawo do odliczenia"),
        ({"odliczenie": "czesciowe", "podstawa_czesciowego": "art90", "proporcja": ""}, "Proporcja odliczenia"),
        ({"srodek_trwaly": ""}, "wybierz tak albo nie"),
    ):
        odp = klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji, **zmiana))
        assert odp.status_code == 400 and zdanie in odp.text, (zmiana, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0
    # te same pola kompletne przechodzą — odmowy były z powodu pól, nie dokumentu
    assert klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji)).status_code == 200


@SPOLKA
def test_zakup_w_walucie_obcej_z_kursem_z_faktury_zadekretuje_w_zlotych(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura w EUR z kursem z dnia roboczego przed wystawieniem: dekret powstaje
    w złotych, kurs zostaje przy dekrecie, a rejestr VAT dostaje te same złotówki.
    Kurs jest w fakturze, więc sieć nie jest potrzebna."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa, waluta="EUR")
    baza_ksiegowa.execute(
        "UPDATE faktura_zakupu SET kurs_nbp = '4,3100', tabela_nbp = '173/A/NBP/2026' WHERE id = 1"
    )
    baza_ksiegowa.commit()

    odp = klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji))

    assert odp.status_code == 200, odp.text
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM dekret_kurs_waluty") == 1
    # Ręcznie: kurs 4,31 zł. Netto 1000 EUR = 4310,00 zł na koncie kosztu 402, VAT 230 EUR = 991,30 zł na 222
    # (odliczony). Rejestr VAT ma te same złotówki w K_42 i K_43, a rozrachunek nosi termin z formularza.
    zapisy = wiersze(ustawienia, "SELECT konto_numer, strona, kwota_grosze FROM zapis")
    assert ("402", "Wn", 431000) in zapisy and ("222", "Wn", 99130) in zapisy, zapisy
    k_42, k_43 = wiersz(ustawienia, "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1")
    assert Decimal(k_42) == Decimal("4310.00") and Decimal(k_43) == Decimal("991.30")
    assert wiersz(ustawienia, "SELECT termin FROM rozrachunek") == ("2026-09-04",)


@SPOLKA
def test_zakup_w_walucie_obcej_bez_kursu_i_bez_nbp_odmawia_i_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    """Faktura bez kursu, a NBP nie odpowiada: strona pokazuje powód odmowy
    i nie zapisuje dekretu, wiersza rejestru VAT ani kursu."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa, waluta="EUR")
    monkeypatch.setattr(
        nbp,
        "pobierz",
        lambda waluta, na_dzien, client=None, **_: nbp.WynikKursu(
            waluta=waluta, na_dzien=na_dzien, blad="NBP nie odpowiada."
        ),
    )

    odp = klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji))

    assert odp.status_code == 200, odp.text
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "Brak kursu EUR" in zadanie.wynik["blad"]
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM dekret_kurs_waluty") == 0


@SPOLKA
def test_dekretacja_czesciowa_zleca_proporcje_z_formularza_i_zadanie_zapisuje_ulamek(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Proporcja `0,5` (50 %) idzie do zadania napisem z formularza i wraca w rejestrze VAT jako ułamek 0.5."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/faktury-zakup/1/zadekretuj",
        data=_dane_dekretu(csrf_sesji, odliczenie="czesciowe", podstawa_czesciowego="art90", proporcja="0,5"),
    )

    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE parametry LIKE '%\"proporcja\": \"0,5\"%'") == 1
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    proporcja, prawo = baza_ksiegowa.execute(
        "SELECT proporcja_odliczenia, prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1"
    ).fetchone()
    assert Decimal(proporcja) == Decimal("0.5") and prawo == "czesciowe"


@SPOLKA
def test_zadekretowana_faktura_nie_oferuje_dekretu_ani_pominiecia(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Czynny dekret zostaje w księgach, a status faktury dalej mówi „niezaksięgowana”. Ekran więc chowa
    „Zadekretuj” i „Nie księguję”, a pominięcie usługa odmawia."""
    _zasiej_zakup_z_dowodem(ustawienia, baza_ksiegowa)
    assert klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji)).status_code == 200
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa).stan == "zakonczone"

    tekst = tekst_widoczny(klient.get("/faktury-zakup/1?rok=2026").text)
    assert "Zadekretuj" not in tekst and "Nie księguję tej faktury" not in tekst

    odp = klient.post("/faktury-zakup/1/pomin", data={**_podstawa(csrf_sesji, TOKEN + "p"), "powod": "test"})
    assert "czynny dekret" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM pominiecie_faktury_zakupu") == 0


@JDG
def test_jdg_nie_ma_dekretacji(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    _zasiej_zakup(baza_ksiegowa)
    assert klient.post("/faktury-zakup/1/zadekretuj", data=_dane_dekretu(csrf_sesji)).status_code == 404


# --- pominięcie ---------------------------------------------------------


@pokrywa_mutacje("pomin_fakture_zakupu", "cofnij_pominiecie_faktury_zakupu")
@DWA_TORY
def test_pominiecie_i_cofniecie_zapisuja_decyzje_z_powodem_w_bazie_i_dzienniku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup(baza_ksiegowa)
    dane = {**_podstawa(csrf_sesji), "powod": "wydatek prywatny"}

    pierwszy = klient.post("/faktury-zakup/1/pomin", data=dane)
    drugi = klient.post("/faktury-zakup/1/pomin", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert wiersze(ustawienia, "SELECT faktura_zakupu_id, powod FROM pominiecie_faktury_zakupu") == [
        (1, "wydatek prywatny")
    ]
    assert "nic nie zapisano drugi raz" in drugi.text
    szczegoly = tekst_widoczny(klient.get("/faktury-zakup/1?rok=2026").text)
    assert "Jednak księguję" in szczegoly and "Zaksięguj do KPiR" not in szczegoly and "Zadekretuj" not in szczegoly

    cofniecie = klient.post(
        "/faktury-zakup/1/cofnij-pominiecie", data=_podstawa(csrf_sesji, "token-cofnij-0123456789abcdef")
    )
    assert cofniecie.status_code == 200, cofniecie.text
    assert liczba(ustawienia, "SELECT count(*) FROM pominiecie_faktury_zakupu") == 0


@DWA_TORY
def test_pominiecie_bez_powodu_to_400_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    _zasiej_zakup(baza_ksiegowa)
    odp = klient.post("/faktury-zakup/1/pomin", data={**_podstawa(csrf_sesji), "powod": "   "})
    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM pominiecie_faktury_zakupu") == 0


@pokrywa_mutacje("oznacz_zakup_jako_reprezentacje")
@JDG
def test_reprezentacja_oznacza_przed_ksiegowaniem_zapisem_w_bazie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej_zakup(baza_ksiegowa)

    odp = klient.post("/faktury-zakup/1/reprezentacja", data=_podstawa(csrf_sesji))

    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE id = 1 AND reprezentacja = 1") == 1
    szczegoly = tekst_widoczny(klient.get("/faktury-zakup/1?rok=2026").text)
    assert "Cofnij oznaczenie reprezentacji" in szczegoly


# --- XML ----------------------------------------------------------------


@JDG
def test_zaksiegowanie_z_kolumna_12_ksieguje_zakup_towarow(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Kolumna kosztu z formularza idzie do KPiR: zakup towarów zostaje w kol. 12, a nie w pozostałych wydatkach
    (kol. 15). Ręcznie: netto 1000,00 zł, prawo pełne, koszt 1000,00 zł w kol. 12, kol. 15 zero."""
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, kolumna_kosztu="12"))
    assert odp.status_code == 200, odp.text
    kol12, kol15 = wiersz(
        ustawienia,
        "SELECT kol12_zakup_towarow, kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = 1",
    )
    assert Decimal(kol12) == Decimal("1000.00") and Decimal(kol15) == Decimal("0")


def test_xml_faktury_idzie_jako_zalacznik_z_katalogu_danych(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    biezace = ustawienia.cfg.sciezka("biezace") / "2026" / "koszty"
    biezace.mkdir(parents=True, exist_ok=True)
    xml = biezace / "zakup-1.xml"
    xml.write_text("<Faktura/>", encoding="utf-8")
    _zasiej_zakup(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = 1", (str(xml),))
    baza_ksiegowa.commit()

    odp = klient.get("/faktury-zakup/1/xml")

    assert odp.status_code == 200, odp.text
    assert odp.headers["content-disposition"].startswith("attachment")
    assert odp.content == b"<Faktura/>"


def test_xml_spoza_katalogow_danych_to_403(klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path_factory):
    obcy = tmp_path_factory.mktemp("obcy") / "cudze.xml"
    obcy.write_text("<x/>", encoding="utf-8")
    _zasiej_zakup(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = 1", (str(obcy),))
    baza_ksiegowa.commit()
    assert klient.get("/faktury-zakup/1/xml").status_code == 403


# --- kurs NBP ------------------------------------------------------------


def _dane_kursu(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_kurs_nbp": "token-kurs-nbp-0123456789",
        "waluta": "EUR",
        "data_wystawienia": "2026-12-01",
    }
    dane.update(zmiany)
    return dane


def test_strona_zakup_mowi_co_program_robi_bez_dowodu_wywozu(klient, csrf_sesji, baza_ksiegowa):
    """Bez dowodu wywozu WDT z przemieszczenia idzie ze stawką krajową w okresie z art. 42 ust. 12, a dowód po terminie
    wykazuje się korektą (zdanie zgodne z `wywoz_przemieszczen_do_okresu`). Stare zdanie, że bez dowodu JPK i VAT-UE
    nie wychodzą, nie wraca na stronę."""
    tekst = tekst_widoczny(klient.get("/faktury-zakup?rok=2026").text)

    assert "Bez dowodu WDT idzie ze stawką krajową w okresie z art. 42 ust. 12" in tekst
    assert "po terminie program wykazuje go korektą" in tekst
    assert "VAT-UE nie wychodzą" not in tekst


def test_formularz_zagraniczny_ma_przycisk_kursu_nbp(klient, csrf_sesji, baza_ksiegowa):
    tekst = tekst_widoczny(klient.get("/faktury-zakup?rok=2026").text)
    assert "Pobierz kurs z NBP" in tekst
    assert 'name="token_kurs_nbp"' in klient.get("/faktury-zakup?rok=2026").text
    # Uczciwa umowa na stronie: pobrany kurs przepisuje CZŁOWIEK.
    assert "tylko TY przepisujesz" in tekst
    # Tekst mówi to, co przepis — kurs VAT z dnia przed obowiązkiem
    # (art. 31a ust. 1), dzień obowiązku jako wcześniejsza z dat
    # wykonania i zapłaty (art. 19a ust. 1 i 8) oraz zwolnienie u
    # usługodawcy od 1.01.2027 (art. 17 ust. 1k).
    assert "art. 31a ust. 1" in tekst
    assert "art. 19a ust. 1 i 8" in tekst
    assert "art. 17 ust. 1k" in tekst


def test_kurs_vat_liczy_dzien_obowiazku_z_wykonania_i_zaplaty(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    # Obowiązek to wcześniejsza z dat wykonania (30.11) i zapłaty (3.12): kurs VAT z dnia 30.11,
    # a program sam podaje dzień do NBP (ostatni dzień roboczy przed nim pokazuje tabela).
    dane = _dane_kursu(csrf_sesji, cel="vat", data_wykonania="2026-11-30", data_zaplaty="2026-12-03")
    odp = klient.post("/faktury-zakup/kurs-nbp", data=dane)
    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert json.loads(zadania[0][0]) == {"waluta": "EUR", "na_dzien": "2026-11-30"}


def test_kurs_vat_dostawy_art17_bez_zaplaty_liczy_dzien_dostawy(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Dostawa towaru z art. 17 jeszcze niezapłacona (pusta data i znacznik). Obowiązek przypada w dniu dostawy
    # 3.12.2026, więc zlecenie kursu idzie na ten dzień (worker NBP szuka kursu z ostatniego dnia roboczego przed nim).
    dane = {
        **_dane_kursu(csrf_sesji, cel="vat", data_wykonania="2026-12-03", data_zaplaty=""),
        "towar_art17": "tak",
        "niezaplacona": "tak",
    }

    odp = klient.post("/faktury-zakup/kurs-nbp", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert json.loads(zadania[0][0]) == {"waluta": "EUR", "na_dzien": "2026-12-03"}


def test_podsumowanie_zbiorcze_pokazuje_bledy_identyfikatorow_zbiorczych():
    """C104#4. Strona pokazuje błąd sprawdzania identyfikatorów zbiorczych. To osobne zadanie `ksef_zbiorcze`,
    więc jego podsumowanie niesie błędy, a podsumowanie pobrania ich już nie ma."""
    from eliczydlo.web.podsumowania_zadan import podsumuj

    wynik = {"wynik": {"sprawdzone": 3, "bledy": ["KSeF odrzucił sprawdzenie: HTTP 403"]}}

    linie = podsumuj("ksef_zbiorcze", wynik)

    assert "Sprawdzono identyfikatory zbiorcze: 3" in linie
    assert "OSTRZEŻENIE (identyfikatory zbiorcze): KSeF odrzucił sprawdzenie: HTTP 403" in linie


def test_podsumowanie_pull_pokazuje_skrot_niezgodny_osobno_od_xsd():
    """Strona pokazuje fakturę z niezgodnym skrótem i naprawiony wiersz osobno od kwarantanny XSD."""
    from eliczydlo.web.podsumowania_zadan import podsumuj

    wynik = {
        "wynik": {
            "srodowisko": "test",
            "okno_od": "2026-08-01",
            "okno_do": "2026-08-20",
            "nowe": [],
            "kwarantanna": [],
            "juz_znane_pominiete": 0,
            "bez_zmian": False,
            "konflikty_rejestru": [],
            "skrot_niezgodny": [
                "1111111111-A1: skrót nie zgadza się z KSeF; faktura nie trafiła do bazy, "
                "następne pobranie spróbuje ponownie"
            ],
            "naprawione": ["2222222222-B2"],
            "ostrzezenia_bezpieczenstwa": [],
        }
    }

    linie = podsumuj("ksef_pull", wynik)

    assert "Skrót nie zgadza się z KSeF (bez zmian w bazie, osobno od XSD): 1." in linie
    assert "Naprawione (zgodny skrót z KSeF): 1." in linie
    assert "NAPRAWIONA 2222222222-B2" in linie
    assert (
        "SKRÓT 1111111111-A1: skrót nie zgadza się z KSeF; faktura nie trafiła do bazy, "
        "następne pobranie spróbuje ponownie"
    ) in linie


def test_podsumowanie_zakupu_w_walucie_pokazuje_kurs_i_zasilony_rejestr():
    """Faktura w EUR zadekretowana ze strony: podsumowanie podaje kurs z tabelą i dniem, jak CLI, a rejestr VAT
    zakupu jest zasilony. Ręcznie: kurs 4,3100 z tabeli A z dnia operacji 10.03.2026; dekret 41, rejestr id 7."""
    from eliczydlo.web.podsumowania_zadan import podsumuj

    wynik = {
        "dekret_id": 41,
        "rejestr_vat_id": 7,
        "kurs": {
            "waluta": "EUR",
            "kurs": "4.3100",
            "tabela": "051/A/NBP/2026",
            "data_kursu": "2026-03-10",
            "zrodlo": "nbp",
        },
    }

    # Zadanie w kolejce zapisuje wynik pod kluczem `wynik` (worker/petla.py), a `podsumuj` czyta ten klucz.
    linie = podsumuj("faktura_zakup_zadekretuj", {"wynik": wynik})

    assert "Zadekretowano: dekret 41." in linie
    assert (
        "Kurs EUR 4,3100 (tabela 051/A/NBP/2026, dzień kursu 2026-03-10, z NBP dla dnia operacji)." in linie
    )
    assert "Zasilono rejestr VAT (zakup): id=7." in linie
    assert not any("NIE zasilony" in linia for linia in linie)


@pokrywa_mutacje("pobierz_kurs_nbp")
def test_pobranie_kursu_zleca_zadanie_do_kolejki_i_jest_jednorazowe(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    dane = _dane_kursu(csrf_sesji)
    pierwszy = klient.post("/faktury-zakup/kurs-nbp", data=dane)
    drugi = klient.post("/faktury-zakup/kurs-nbp", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("kurs_nbp_pobierz", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry == {"waluta": "EUR", "na_dzien": "2026-12-01"}


def test_pobranie_kursu_bez_waluty_albo_daty_to_400_i_pusto_w_kolejce(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    for brak in ({"waluta": ""}, {"data_wystawienia": ""}, {"data_wystawienia": "jutro"}):
        odp = klient.post("/faktury-zakup/kurs-nbp", data=_dane_kursu(csrf_sesji, **brak))
        assert odp.status_code == 400, (brak, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_pobranie_kursu_bez_tokenu_to_400(klient, csrf_sesji, ustawienia):
    assert (
        klient.post(
            "/faktury-zakup/kurs-nbp",
            data={"csrf": csrf_sesji, "waluta": "EUR", "data_wystawienia": "2026-12-01"},
        ).status_code
        == 400
    )
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def _nbp_transport(monkeypatch, tabela: dict[str, tuple[str, dict[str, str]]] | None) -> None:
    """Podmienia fabrykę `httpx.Client` na transport z odpowiedzią api.nbp.pl
    — prawdziwa droga worker -> `polecenia.pobierz_kurs_nbp` ->
    `uslugi.kursy` -> `kursy.nbp` biegnie cała, na atrapie sieci."""
    oryginalny = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if tabela is None:
            return httpx.Response(500, text="unavailable")
        numer, kursy = tabela["2026-11-30"]
        dzien = str(request.url).split("/tables/A/")[1].split("/")[0]
        if dzien not in tabela:
            return httpx.Response(404, json={"code": 404, "message": "Not Found - Brak danych"})
        pozycje = ", ".join(
            f'{{"currency":"test","code":"{k}","mid":{v}}}' for k, v in kursy.items()
        )
        return httpx.Response(
            200,
            text=f'[{{"table":"A","no":"{numer}","effectiveDate":"{dzien}","rates":[{pozycje}]}}]',
        )

    def fabryka(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


def test_cala_droga_kursu_strona_kolejka_worker_zdania_i_dziennik(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona -> kolejka -> worker -> `uslugi.kursy` -> api.nbp.pl (atrapa),
    a na ekranie PROPOZYCJA do przepisania. Faktura (tu: pusta tabela
    `faktura_zakupu`) niczego nie dostaje — kurs wchodzi do dokumentów
    wyłącznie przez formularz, który człowiek wypełnia i zapisuje sam."""
    _nbp_transport(monkeypatch, {"2026-11-30": ("232/A/NBP/2026", {"EUR": "4.4732"})})

    odp = klient.post("/faktury-zakup/kurs-nbp", data=_dane_kursu(csrf_sesji))
    assert odp.status_code == 200, odp.text
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert "4,4732" in tekst and "232/A/NBP/2026" in tekst
    assert "program sam niczego nie wpisuje" in tekst
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu") == 0
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'",
        )
        == 1
    )


def test_cala_droga_kursu_awaria_sieci_daje_zdanie_o_ponowieniu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    _nbp_transport(monkeypatch, None)
    odp = klient.post("/faktury-zakup/kurs-nbp", data=_dane_kursu(csrf_sesji))
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa).stan == "zakonczone"
    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert "NIE POBRANO kursu EUR" in tekst
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'",
        )
        == 0
    )


# --- Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061) ---


@JDG
def test_regula_z_ulamkiem_zapisuje_proporcje_jak_parser_domeny(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    odp = klient.post(
        "/faktury-zakup/regula-dodaj",
        data={
            **_podstawa(csrf_sesji),
            "nip": "1112223344",
            "kolumna_kosztu": "15",
            "odliczenie": "czesciowe",
            "proporcja": "0,5",
            "podstawa_czesciowego": "art90",
            "srodek_trwaly": "nie",
        },
    )
    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia, "SELECT prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego FROM regula_zakupu"
    ) == (
        "czesciowe",
        "0.5",
        "art90",
    )


@JDG
def test_regula_czesciowa_bez_zrodla_to_odmowa_przed_zapisem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    odp = klient.post(
        "/faktury-zakup/regula-dodaj",
        data={
            **_podstawa(csrf_sesji),
            "nip": "1112223344",
            "kolumna_kosztu": "15",
            "odliczenie": "czesciowe",
            "proporcja": "0,5",
            "podstawa_czesciowego": "",
            "srodek_trwaly": "nie",
        },
    )
    assert odp.status_code == 400, odp.text
    assert "Wybierz źródło proporcji" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 0


@JDG
def test_szczegoly_pokazuja_nie_dla_reguly_bez_srodka_trwalego(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """E124 critical: reguła z `srodek_trwaly = 0` niesie napis "nie", który w szablonie był prawdą w Jinja, więc
    zaznaczenie wypadało na "Tak". Teraz zaznacza "Nie" i nie zaznacza "Tak" (reguła bez środka: K_40/K_41 vs K_42/K_43)."""
    klient.post(
        "/faktury-zakup/regula-dodaj",
        data={
            **_podstawa(csrf_sesji),
            "nip": "1112223344",
            "kolumna_kosztu": "15",
            "odliczenie": "pelne",
            "proporcja": "",
            "srodek_trwaly": "nie",
        },
    )
    wstaw_fakture_zakupu(baza_ksiegowa, sprzedawca_nip="1112223344")

    html = klient.get("/faktury-zakup/1?rok=2026").text

    assert re.search(r'name="srodek_trwaly" value="nie"[^>]*checked', html)
    assert not re.search(r'name="srodek_trwaly" value="tak"[^>]*checked', html)


@pokrywa_mutacje("dodaj_regule_zakupu")
@JDG
def test_regula_zapisana_na_stronie_zostaje_w_bazie_i_w_dzienniku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    odp = klient.post(
        "/faktury-zakup/regula-dodaj",
        data={
            **_podstawa(csrf_sesji),
            "nip": "1112223344",
            "kolumna_kosztu": "15",
            "odliczenie": "pelne",
            "proporcja": "",
            "srodek_trwaly": "nie",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Reguła #1 zapisana" in odp.text
    assert wiersz(
        ustawienia,
        "SELECT sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, "
        "srodek_trwaly, proporcja_odliczenia FROM regula_zakupu",
    ) == ("1112223344", "15", "pelne", 0, None)
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = "
            "'regula_zakupu_dodana' AND encja = 'regula_zakupu'",
        )
        == 1
    )
    # Druga reguła dla tego samego NIP jest odmawiana: zmiana decyzji to
    # usunięcie starej reguły i zapis nowej, nie cicha podmiana podpowiedzi.
    drugi = klient.post(
        "/faktury-zakup/regula-dodaj",
        data={
            **_podstawa(csrf_sesji, "token-regula-dodaj-2"),
            "nip": "1112223344",
            "kolumna_kosztu": "12",
            "odliczenie": "brak",
            "proporcja": "",
            "srodek_trwaly": "nie",
        },
    )
    assert drugi.status_code == 200, drugi.text
    assert "już istnieje" in drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 1


@JDG
def test_podpowiedz_reguly_na_szczegolach_trafia_mimo_innej_pisowni_nip(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura z NIP sprzedawcy z myślnikami dostaje podpowiedź reguły zapisanej bez nich: strona
    normalizuje NIP w usłudze, tak jak okno. Ta sama usługa, więc okno i strona nie mogą się rozjechać."""
    polecenia.dodaj_regule_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy("reguła zakupu: podpowiedź"),
        sprzedawca_nip="1112223344",
        kolumna_kosztu="13",
        prawo_do_odliczenia="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    wstaw_fakture_zakupu(baza_ksiegowa, sprzedawca_nip="111-222-33-44")

    html = klient.get("/faktury-zakup/1?rok=2026").text

    assert "Reguła zakupu dla NIP 1112223344 podpowiada wartości poniżej" in html


@pytest.mark.parametrize(
    ("srodek_trwaly", "zaznaczone", "nie_zaznaczone"),
    [(False, "nie", "tak"), (True, "tak", "nie")],
)
@JDG
def test_regula_zaznacza_srodek_trwaly_zgodnie_z_decyzja(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, srodek_trwaly, zaznaczone, nie_zaznaczone
):
    """Trasa podaje w formularzu napis „tak” albo „nie”, a napis „nie” jest w Pythonie prawdziwy. Szablon
    przekazuje napis wprost, więc reguła bez środka trwałego zaznacza „Nie”, a z nim „Tak”. Dawniej
    każda reguła zaznaczała „Tak”, co przy zwykłym zakupie zmieniało VAT na K_40/K_41."""
    polecenia.dodaj_regule_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy("reguła zakupu: środek trwały na szczegółach"),
        sprzedawca_nip="1112223344",
        kolumna_kosztu="13",
        prawo_do_odliczenia="pelne",
        proporcja=None,
        srodek_trwaly=srodek_trwaly,
    )
    wstaw_fakture_zakupu(baza_ksiegowa)

    html = klient.get("/faktury-zakup/1?rok=2026").text

    assert f'name="srodek_trwaly" value="{zaznaczone}" checked' in html
    assert f'name="srodek_trwaly" value="{nie_zaznaczone}" checked' not in html


@JDG
def test_reprezentacja_na_szczegolach_jest_w_kpir(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Oznaczenie reprezentacji idzie przez `wymagaj_ksiege_podatkowej`, więc na księgach handlowych
    formularz nie jest ofertą. W KPiR jest."""
    wstaw_fakture_zakupu(baza_ksiegowa)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert "Oznacz jako reprezentację" in html


@SPOLKA
def test_reprezentacja_na_szczegolach_nie_jest_oferta_dla_spolki(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    wstaw_fakture_zakupu(baza_ksiegowa)
    odp = klient.get("/faktury-zakup/1?rok=2026")
    assert odp.status_code == 200, odp.text
    assert "Oznacz jako reprezentację" not in odp.text


@pokrywa_mutacje("usun_regule_zakupu")
@JDG
def test_regula_usunieta_na_stronie_znika_i_zostawia_pelny_stan_w_dzienniku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    polecenia.dodaj_regule_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy("zasiew reguły"),
        sprzedawca_nip="1112223344",
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    )

    odp = klient.post(
        "/faktury-zakup/regula-usun",
        data={**_podstawa(csrf_sesji), "regula_id": "1"},
    )

    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 0
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = "
            "'regula_zakupu_usunieta' AND encja = 'regula_zakupu'",
        )
        == 1
    )
    # Nieznane id to odmowa z treścią, nie ciche nicnierobienie.
    drugi = klient.post(
        "/faktury-zakup/regula-usun",
        data={**_podstawa(csrf_sesji, "token-regula-usun-2"), "regula_id": "99"},
    )
    assert drugi.status_code == 200, drugi.text
    assert "Brak reguły księgowania" in drugi.text


@pokrywa_mutacje("odrzuc_propozycje_reguly")
@JDG
def test_propozycja_odrzucona_na_stronie_zostaje_w_bazie_i_nie_wraca(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _ustaw_kpir(ustawienia, {"prog_reguly_zakupu": 2})
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    for numer in (1, 2):
        faktura_id = wstaw_fakture_zakupu(
            baza_ksiegowa,
            faktura_id=numer,
            nr_ksef=f"KSEF-Z{numer}",
            numer=f"FV/Z/{numer}",
        )
        _zapisz_xml_zakupu(ustawienia, baza_ksiegowa, faktura_id=faktura_id)
        polecenia.zaksieguj_fakture_zakupu(
            ustawienia.cfg,
            baza_ksiegowa,
            faktura_id,
            kontekst=kontekst_testowy(f"księgowanie {numer}"),
            miesiac="2026-08",
            kolumna_kosztu="15",
            odliczenie="pelne",
        )
    assert polecenia.pobierz_propozycje_regul_zakupu(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy()
    ) != ()

    odp = klient.post(
        "/faktury-zakup/propozycja-odrzuc",
        data={**_podstawa(csrf_sesji), "nip": "1112223344"},
    )

    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia,
        "SELECT sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia FROM "
        "odrzucona_propozycja_reguly",
    ) == ("1112223344", "15", "pelne")
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = "
            "'regula_zakupu_propozycja_odrzucona'",
        )
        == 1
    )
    # Ta sama propozycja nie wraca na listę, dopóki decyzje wyglądają tak samo.
    assert polecenia.pobierz_propozycje_regul_zakupu(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy()
    ) == ()


# --- poprawka po odmowie: anulowania, dowody, magazyn call-off, reguły (trasy z odmową zwalniającą token) ---


@pokrywa_mutacje("anuluj_dokument_wewnetrzny")
@JDG
def test_anulowanie_wewnetrznego_bez_powodu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Brak powodu to odmowa usługi przed zapisem: token zwalnia się, a poprawiony powód tym samym formularzem anuluje
    dokument."""
    klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji))
    dane = {
        **_podstawa(csrf_sesji, "token-anulowanie-wew-poprawka"),
        "dowod": "WEW/2026/0001",
        "potwierdzenie": "ANULUJ WEW/2026/0001",
    }

    odmowa = klient.post("/faktury-zakup/dokument-wewnetrzny/anuluj", data={**dane, "powod": ""})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny WHERE anulowany_powod IS NULL") == 1

    poprawka = klient.post(
        "/faktury-zakup/dokument-wewnetrzny/anuluj", data={**dane, "powod": "pomyłka przy wpisie"}
    )
    assert poprawka.status_code == 200, poprawka.text
    assert "Anulowano WEW/2026/0001" in poprawka.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_wewnetrzny") == ("pomyłka przy wpisie",)


@pokrywa_mutacje("anuluj_przemieszczenie")
@JDG
def test_anulowanie_przemieszczenia_bez_powodu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200
    dane = {
        **_podstawa(csrf_sesji, "token-anulowanie-przem-poprawka"),
        "dowod": "WEW/2027/0001",
        "potwierdzenie": "ANULUJ WEW/2027/0001",
    }

    odmowa = klient.post("/faktury-zakup/przemieszczenie/anuluj", data={**dane, "powod": ""})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie WHERE anulowany_powod IS NULL") == 1

    poprawka = klient.post("/faktury-zakup/przemieszczenie/anuluj", data={**dane, "powod": "pomyłka w dacie"})
    assert poprawka.status_code == 200, poprawka.text
    assert "Anulowano przemieszczenie WEW/2027/0001" in poprawka.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_przemieszczenie") == ("pomyłka w dacie",)


@pokrywa_mutacje("zapisz_dowod_przemieszczenia")
@JDG
def test_dowod_wywozu_bez_opisu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200
    dane = {
        **_podstawa(csrf_sesji, "token-dowod-wywozu-poprawka"),
        "numer": "WEW/2027/0001",
        "data_otrzymania": "2027-03-20",
    }

    odmowa = klient.post("/faktury-zakup/przemieszczenie/dowod", data={**dane, "dokument": ""})

    assert odmowa.status_code == 400, odmowa.text
    assert "Podaj opis dowodu" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM dowod_wywozu_przemieszczenia") == 0

    poprawka = klient.post("/faktury-zakup/przemieszczenie/dowod", data={**dane, "dokument": "CMR 123/2027"})
    assert poprawka.status_code == 200, poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM dowod_wywozu_przemieszczenia") == 1


@pokrywa_mutacje("zapisz_stawke_przemieszczenia")
@JDG
def test_stawka_krajowa_spoza_listy_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200
    dane = {**_podstawa(csrf_sesji, "token-stawka-przem-poprawka"), "numer": "WEW/2027/0001"}

    odmowa = klient.post("/faktury-zakup/przemieszczenie/stawka", data={**dane, "stawka_vat": "7"})
    poprawka = klient.post("/faktury-zakup/przemieszczenie/stawka", data={**dane, "stawka_vat": "23"})

    assert odmowa.status_code == 400, odmowa.text
    assert "wpisz 23, 8 albo 5" in odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert str(wiersz(ustawienia, "SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie")[0]) == "23"


@pokrywa_mutacje("zamknij_wylaczenie")
@JDG
def test_powrot_wylaczenia_przed_wyjazdem_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    _wylaczenie_w_2027(klient, csrf_sesji, baza_ksiegowa, ustawienia)
    dane = {**_podstawa(csrf_sesji, "token-powrot-wylaczenia-poprawka"), "dowod": "WEW/2027/0001"}

    odmowa = klient.post("/faktury-zakup/wylaczenie/powrot", data={**dane, "data": "2027-02-05"})

    assert odmowa.status_code == 400, odmowa.text
    assert wiersz(ustawienia, "SELECT data_powrotu FROM rejestr_vat_przemieszczenie") == (None,)

    poprawka = klient.post("/faktury-zakup/wylaczenie/powrot", data={**dane, "data": "2027-03-20"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT data_powrotu FROM rejestr_vat_przemieszczenie") == ("2027-03-20",)


@pokrywa_mutacje("ustanie_wylaczenia")
@JDG
def test_ustanie_wylaczenia_przed_wyjazdem_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    _wylaczenie_w_2027(klient, csrf_sesji, baza_ksiegowa, ustawienia)
    dane = {
        **_podstawa(csrf_sesji, "token-ustanie-wylaczenia-poprawka"),
        "dowod": "WEW/2027/0001",
        "nr_vat_ue": "DE123456789",
    }

    odmowa = klient.post("/faktury-zakup/wylaczenie/ustanie", data={**dane, "data": "2027-02-05"})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 1

    poprawka = klient.post("/faktury-zakup/wylaczenie/ustanie", data={**dane, "data": "2027-03-10"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersze(
        ustawienia, "SELECT rodzaj, okres, podstawa, wylaczenie_id, k_21 FROM rejestr_vat_przemieszczenie ORDER BY id"
    ) == [
        ("wylaczenie", "2027-02", "art. 13 ust. 4 pkt 6", None, None),
        ("wdt", "2027-03", "art. 13 ust. 5", 1, "5000.00"),
    ]


@pokrywa_mutacje("anuluj_call_off")
@JDG
def test_anulowanie_wysylki_call_off_bez_powodu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-anuluj-poprawka").status_code == 200
    dane = {
        **_podstawa(csrf_sesji, "token-call-off-anuluj-poprawka"),
        "call_off_id": "1",
        "potwierdzenie": "ANULUJ WYSYŁKA 1",
    }

    odmowa = klient.post("/faktury-zakup/call-off/anuluj", data={**dane, "powod": ""})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off WHERE anulowany_powod IS NULL") == 1

    poprawka = klient.post("/faktury-zakup/call-off/anuluj", data={**dane, "powod": "pomyłka w adresie"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_call_off") == ("pomyłka w adresie",)


@pokrywa_mutacje("anuluj_zdarzenie_call_off")
@JDG
def test_anulowanie_przejecia_bez_powodu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-zdarzenie-poprawka").status_code == 200
    przejecie = klient.post(
        "/faktury-zakup/call-off/przejecie",
        data={
            **_podstawa(csrf_sesji, "token-call-off-przejecie-zdarzenie-poprawka"),
            "call_off_id": "1",
            "data": "2027-08-15",
        },
    )
    assert przejecie.status_code == 200, przejecie.text
    dane = {
        **_podstawa(csrf_sesji, "token-anuluj-zdarzenie-poprawka"),
        "zdarzenie_id": "1",
        "potwierdzenie": "ANULUJ ZDARZENIE 1",
    }

    odmowa = klient.post("/faktury-zakup/call-off/anuluj-zdarzenie", data={**dane, "powod": ""})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(
        ustawienia, "SELECT count(*) FROM rejestr_vat_call_off_zdarzenie WHERE anulowany_powod IS NULL"
    ) == 1

    poprawka = klient.post("/faktury-zakup/call-off/anuluj-zdarzenie", data={**dane, "powod": "pomyłka w dacie"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_call_off_zdarzenie") == ("pomyłka w dacie",)


@pokrywa_mutacje("zapisz_call_off")
@JDG
def test_wysylka_call_off_bez_adresu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    dane = {
        **_podstawa(csrf_sesji, "token-call-off-dodaj-bez-adresu"),
        "nazwa_nabywcy": "Muster GmbH",
        "nr_vat_nabywcy": "DE987654321",
        "nr_vat_wlasny": "DE123456789",
        "data_wysylki": "2027-01-10",
        "data_wprowadzenia": "2027-01-10",
        "wartosc": "15000,00",
        "adres_magazynu": "",
        "opis": "pompy hydrauliczne",
        "ilosc": "120 sztuk",
    }

    odmowa = klient.post("/faktury-zakup/call-off", data=dane)

    assert odmowa.status_code == 400, odmowa.text
    assert "wymaga adresu magazynu" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off") == 0

    poprawka = klient.post("/faktury-zakup/call-off", data={**dane, "adres_magazynu": "Lagerstrasse 1, 10115 Berlin"})
    assert poprawka.status_code == 200, poprawka.text
    assert "Zapisano wysyłkę call-off id=1" in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off") == 1


@pokrywa_mutacje("przejecie_call_off")
@JDG
def test_przejecie_po_terminie_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-przejecie-poprawka").status_code == 200
    dane = {**_podstawa(csrf_sesji, "token-call-off-przejecie-poprawka"), "call_off_id": "1"}

    odmowa = klient.post("/faktury-zakup/call-off/przejecie", data={**dane, "data": "2028-01-11"})

    assert odmowa.status_code == 400, odmowa.text
    assert "Termin przejęcia minął" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off_zdarzenie") == 0

    poprawka = klient.post("/faktury-zakup/call-off/przejecie", data={**dane, "data": "2027-08-15"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT rodzaj, data FROM rejestr_vat_call_off_zdarzenie") == ("przejecie", "2027-08-15")


@pokrywa_mutacje("powrot_call_off")
@JDG
def test_powrot_po_terminie_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    # Daty testu leżą w przyszłości względem zegara maszyny, więc dzień podmieniamy jak w innych testach zdarzeń.
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-powrot-poprawka").status_code == 200
    dane = {**_podstawa(csrf_sesji, "token-call-off-powrot-poprawka"), "call_off_id": "1"}

    odmowa = klient.post("/faktury-zakup/call-off/powrot", data={**dane, "data": "2028-01-11"})

    assert odmowa.status_code == 400, odmowa.text
    assert "Powrót towaru musi być w terminie" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off_zdarzenie") == 0

    poprawka = klient.post("/faktury-zakup/call-off/powrot", data={**dane, "data": "2027-08-15"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT rodzaj, data FROM rejestr_vat_call_off_zdarzenie") == ("powrot", "2027-08-15")


@pokrywa_mutacje("ustanie_call_off")
@JDG
def test_ustanie_call_off_z_nieznanym_powodem_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-ustanie-poprawka").status_code == 200
    dane = {**_podstawa(csrf_sesji, "token-call-off-ustanie-poprawka"), "call_off_id": "1", "data": "2027-09-01"}

    odmowa = klient.post("/faktury-zakup/call-off/ustanie", data={**dane, "powod": "inny"})

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0

    poprawka = klient.post("/faktury-zakup/call-off/ustanie", data={**dane, "powod": "utrata"})
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT rodzaj, data_przemieszczenia, k_21 FROM rejestr_vat_przemieszczenie") == (
        "wdt",
        "2027-09-01",
        "15000.00",
    )


@pokrywa_mutacje("rozlicz_call_off")
@JDG
def test_rozliczenie_call_off_w_dniu_terminu_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-call-off-dodaj-rozlicz-poprawka").status_code == 200
    dane = {**_podstawa(csrf_sesji, "token-call-off-rozlicz-poprawka"), "call_off_id": "1"}

    odmowa = klient.post("/faktury-zakup/call-off/rozlicz", data={**dane, "na_dzien": "2028-01-10"})

    assert odmowa.status_code == 400, odmowa.text
    assert "Termin przejęcia trwa do 2028-01-10" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 0

    poprawka = klient.post("/faktury-zakup/call-off/rozlicz", data={**dane, "na_dzien": "2028-01-11"})
    assert poprawka.status_code == 200, poprawka.text
    assert "WEW/2028/0001" in poprawka.text
    assert wiersz(ustawienia, "SELECT rodzaj, data_przemieszczenia FROM rejestr_vat_przemieszczenie") == (
        "wdt",
        "2028-01-11",
    )


@pokrywa_mutacje("dodaj_regule_zakupu")
@JDG
def test_regula_z_zlym_nipem_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dane = {
        **_podstawa(csrf_sesji, "token-regula-dodaj-nip-poprawka"),
        "kolumna_kosztu": "15",
        "odliczenie": "pelne",
        "proporcja": "",
        "srodek_trwaly": "nie",
    }

    # Odmowa `odpowiedz_wyniku` ma status 200 jak w pulpicie (okres_miesiaca.py), a treść niesie `blad`.
    odmowa = klient.post("/faktury-zakup/regula-dodaj", data={**dane, "nip": "111"})

    assert odmowa.status_code == 200, odmowa.text
    assert 'class="blad"' in odmowa.text
    assert "dziesięcioma cyframi" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 0

    poprawka = klient.post("/faktury-zakup/regula-dodaj", data={**dane, "nip": "1112223344"})
    assert poprawka.status_code == 200, poprawka.text
    assert "Reguła #1 zapisana" in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 1


@pokrywa_mutacje("usun_regule_zakupu")
@JDG
def test_usuniecie_nieznanej_reguly_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Usunięcie reguły, której nie ma, to odmowa przed zapisem. Poprawka to ten sam formularz z tym samym tokenem
    i tymi samymi danymi, wysłany po utworzeniu reguły: wykonuje się tylko dlatego, że odmowa zwolniła token.
    Odmowa ma status 200 (`odpowiedz_wyniku`)."""
    dane = _podstawa(csrf_sesji, "token-regula-usun-poprawka")

    odmowa = klient.post("/faktury-zakup/regula-usun", data={**dane, "regula_id": "1"})

    assert odmowa.status_code == 200, odmowa.text
    assert 'class="blad"' in odmowa.text
    assert "Brak reguły księgowania zakupu id=1" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 0

    polecenia.dodaj_regule_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy("zasiew reguly do poprawki"),
        sprzedawca_nip="1112223344",
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    )
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 1

    poprawka = klient.post("/faktury-zakup/regula-usun", data={**dane, "regula_id": "1"})
    assert poprawka.status_code == 200, poprawka.text
    assert "Reguła #1 usunięta" in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM regula_zakupu") == 0


@pokrywa_mutacje("odrzuc_propozycje_reguly")
@JDG
def test_odrzucenie_propozycji_bez_propozycji_zwalnia_token_i_poprawka_sie_uda(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    """Odrzucenie propozycji, której jeszcze nie ma, to odmowa przed zapisem. Ten sam formularz z tym samym tokenem
    i tymi samymi danymi wykonuje się po powstaniu propozycji: to dowód zwolnienia tokenu."""
    _ustaw_kpir(ustawienia, {"prog_reguly_zakupu": 2})
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    dane = _podstawa(csrf_sesji, "token-propozycja-odrzuc-poprawka")

    odmowa = klient.post("/faktury-zakup/propozycja-odrzuc", data={**dane, "nip": "1112223344"})

    assert odmowa.status_code == 200, odmowa.text
    assert 'class="blad"' in odmowa.text
    assert "Brak propozycji reguły dla NIP 1112223344" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM odrzucona_propozycja_reguly") == 0

    for numer in (1, 2):
        faktura_id = wstaw_fakture_zakupu(
            baza_ksiegowa,
            faktura_id=numer,
            nr_ksef=f"KSEF-Z{numer}",
            numer=f"FV/Z/{numer}",
        )
        _zapisz_xml_zakupu(ustawienia, baza_ksiegowa, faktura_id=faktura_id)
        polecenia.zaksieguj_fakture_zakupu(
            ustawienia.cfg,
            baza_ksiegowa,
            faktura_id,
            kontekst=kontekst_testowy(f"ksiegowanie poprawka {numer}"),
            miesiac="2026-08",
            kolumna_kosztu="15",
            odliczenie="pelne",
        )

    poprawka = klient.post("/faktury-zakup/propozycja-odrzuc", data={**dane, "nip": "1112223344"})
    assert poprawka.status_code == 200, poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM odrzucona_propozycja_reguly") == 1


# --- prawo do odliczenia na formularzach (werdykt G-F01-1) -----------------


@JDG
def test_szczegoly_nie_zaznaczaja_prawa_do_odliczenia(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Formularz księgowania nie podsuwa prawa do odliczenia: żadna opcja nie jest zaznaczona i nie ma
    pustej opcji. Zwolniony nie dostaje więc `pelne` ani `brak` bez wyboru; jawny wybór `brak` księguje się
    tak, jak wybrano."""
    oznacz_profil_vat(baza_ksiegowa, status_vat="zwolniony")
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)

    tekst = klient.get("/faktury-zakup/1?rok=2026").text
    assert not re.search(r'name="odliczenie" value="[^"]*" checked', tekst)
    assert 'name="odliczenie" value="" ' not in tekst

    odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji, odliczenie="brak"))
    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia, "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1"
    ) == ("brak",)


@JDG
def test_formularz_zagraniczny_mowi_co_dzieje_sie_z_adresem_przy_art17(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Usługa przyjmuje adres dostawcy przy dostawie towaru z art. 17 i zapisuje go w fakturze, więc etykieta pola
    nie może kazać zostawić go pustym."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    tekst = klient.get("/faktury-zakup?rok=2026").text

    # Etykieta w `zakup.html` mówi, że adres idzie do faktury też przy art. 17, a nie każe zostawić go pustym.
    assert "przy art. 17 idzie też do faktury" in tekst
    assert "Przy dostawie towaru art. 17 zostaw puste" not in tekst


@JDG
def test_formularz_reguly_pokazuje_trzy_kody_i_nic_nie_zaznacza(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Ręczna reguła na liście ma wybór z kodami, które przyjmuje `dodaj_regule` (pelne, czesciowe,
    brak), bez pustej opcji i bez zaznaczenia: wybiera właściciel, a pusty wybór to odmowa 400."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    tekst = klient.get("/faktury-zakup?rok=2026").text
    assert 'name="odliczenie" value="pelne" required>' in tekst
    assert 'name="odliczenie" value="czesciowe" required>' in tekst
    assert 'name="odliczenie" value="brak" required>' in tekst
    assert 'name="odliczenie" value="" required>' not in tekst
    assert not re.search(r'name="odliczenie" value="[^"]*" checked', tekst)


@JDG
@pytest.mark.parametrize(
    ("kpir", "zdanie"),
    [
        ({"prog_reguly_zakupu": 3}, "Próg propozycji: 3 jednakowe decyzje dla tego samego NIP sprzedawcy."),
        ({"prog_reguly_zakupu": 1}, "Próg propozycji: 1 jednakowa decyzja dla tego samego NIP sprzedawcy."),
        ({}, "Propozycje reguł są wyłączone, bo config.toml nie ma klucza [kpir] prog_reguly_zakupu. Regułę można dodać ręcznie."),
    ],
)
def test_strona_zakupu_pokazuje_prog_z_configu_w_odmianie_albo_wylaczenie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, kpir, zdanie
):
    """Zdanie pod nagłówkiem reguł składa trasa z configu: próg z odmianą, a bez progu informacja o wyłączeniu."""
    _ustaw_kpir(ustawienia, kpir)
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    odp = klient.get("/faktury-zakup?rok=2026")

    assert odp.status_code == 200, odp.text[:300]
    assert zdanie in odp.text


@JDG
@pytest.mark.parametrize(
    ("prog", "poczatek_tresci_odmowy"),
    [
        ("3", "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą całkowitą bez cudzysłowu"),
        (0, "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą dodatnią"),
    ],
)
def test_strona_zakupu_z_blednym_progiem_sie_wyswietla_i_mowi_co_poprawic(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, prog, poczatek_tresci_odmowy
):
    """Błędny próg nie wywraca strony: odpowiedź to 200, a zdanie pod nagłówkiem niesie treść odmowy z configu."""
    _ustaw_kpir(ustawienia, {"prog_reguly_zakupu": prog})
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    odp = klient.get("/faktury-zakup?rok=2026")

    assert odp.status_code == 200, odp.text[:300]
    assert poczatek_tresci_odmowy in odp.text


@JDG
@pytest.mark.parametrize("prog", ["3", 0])
def test_zaksieguj_z_blednym_progiem_pokazuje_potwierdzenie_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, prog
):
    """Użytkownik z błędnym progiem w configu dostaje potwierdzenie zapisu: zakup jest w KPiR i w rejestrze VAT,
    a odpowiedź strony mówi też, co poprawić w configu."""
    _ustaw_kpir(ustawienia, {"prog_reguly_zakupu": prog})
    _zasiej_zakup_w_kpir(ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'")

    odp = klient.post("/faktury-zakup/1/zaksieguj", data=_dane_zaksiegowania(csrf_sesji))

    assert odp.status_code == 200, odp.text
    assert "Zaksięgowano jako kpir_wpis id=" in odp.text
    assert "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'") == przed + 1
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1") == 1


@SPOLKA
def test_strona_zakupu_spolki_nie_czyta_progu(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Spółka nie prowadzi reguł KPiR, więc zły próg w configu jej nie dotyczy: strona zakupów odpowiada
    i nie ma w niej zdania o progu."""
    _ustaw_kpir(ustawienia, {"prog_reguly_zakupu": "3"})

    odp = klient.get("/faktury-zakup?rok=2026")

    assert odp.status_code == 200, odp.text[:300]
    assert "Propozycje reguł są wyłączone" not in odp.text
    assert "Próg propozycji" not in odp.text


@JDG
def test_formularz_leasingu_na_fakturze_zakupu_nie_podaje_limitu_sprzed_2026(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Leasing i najem (pkt 47a) liczą lit. c z limitem 100 000 zł: samochodu nie ma w ewidencji podatnika,
    # więc art. 30 ustawy z 2.12.2021 go nie obejmuje. Dopisek o 150 000 zł obiecywałby kwotę inną niż ta, którą liczy program.
    wstaw_fakture_zakupu(baza_ksiegowa)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert 'name="leasing_kategoria"' in html
    assert "(emisja CO2 od 50 g/km)" in html
    assert "wprowadzony przed 1.01.2026" not in html


@pokrywa_mutacje("zapisz_przemieszczenie", "anuluj_przemieszczenie")
@JDG
def test_anulowanie_przemieszczenia_na_stronie_zdejmuje_wpis_z_jpk(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200

    # Zły potwierdzenie (inny numer) to odmowa przed zapisem: wpis zostaje bez anulowania.
    zle = klient.post(
        "/faktury-zakup/przemieszczenie/anuluj",
        data={
            **_podstawa(csrf_sesji, "token-anuluj-przemieszczenie-zle"),
            "dowod": "WEW/2027/0001",
            "powod": "pomyłka",
            "potwierdzenie": "ANULUJ WEW/2027/0002",
        },
    )
    assert zle.status_code == 400, zle.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_przemieszczenie") == (None,)

    odp = klient.post(
        "/faktury-zakup/przemieszczenie/anuluj",
        data={
            **_podstawa(csrf_sesji, "token-anuluj-przemieszczenie"),
            "dowod": "WEW/2027/0001",
            "powod": "pomyłka",
            "potwierdzenie": "ANULUJ WEW/2027/0001",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Anulowano przemieszczenie WEW/2027/0001" in odp.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_przemieszczenie") == ("pomyłka",)
    assert liczba(
        ustawienia,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.przemieszczenie.anulowanie'",
    ) == 1


@pokrywa_mutacje("zapisz_dowod_przemieszczenia")
@JDG
def test_dowod_wywozu_na_stronie_z_pustym_dokumentem_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    # Dzień programu ustawiony, bo dowód z datą 10.05.2027 nie może wyprzedzać zegara maszyny.
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200

    # Pusty dokument to odmowa przed zapisem: dowodu nie ma.
    odp = klient.post(
        "/faktury-zakup/przemieszczenie/dowod",
        data={
            **_podstawa(csrf_sesji, "token-dowod-przemieszczenia-zle"),
            "numer": "WEW/2027/0001",
            "data_otrzymania": "2027-05-10",
            "dokument": "  ",
        },
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM dowod_wywozu_przemieszczenia") == 0


@pokrywa_mutacje("zapisz_dowod_przemieszczenia")
@JDG
def test_dowod_wywozu_przemieszczenia_na_stronie_zapisuje_sie_i_odmawia_drugiego(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    # Dzień programu ustawiony, bo dowód z datą 10.05.2027 nie może wyprzedzać zegara maszyny.
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200

    dowod = {
        **_podstawa(csrf_sesji, "token-dowod-przemieszczenia"),
        "numer": "WEW/2027/0001",
        "data_otrzymania": "2027-05-10",
        "dokument": "CMR 2027/0001",
    }
    odp = klient.post("/faktury-zakup/przemieszczenie/dowod", data=dowod)
    assert odp.status_code == 200, odp.text
    assert "Zapisano dowód wywozu przemieszczenia WEW/2027/0001 z dnia 2027-05-10" in odp.text
    assert wiersz(ustawienia, "SELECT data_otrzymania, dokument FROM dowod_wywozu_przemieszczenia") == (
        "2027-05-10",
        "CMR 2027/0001",
    )
    assert liczba(
        ustawienia,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'",
    ) == 1

    drugi = klient.post(
        "/faktury-zakup/przemieszczenie/dowod",
        data={**dowod, **_podstawa(csrf_sesji, "token-dowod-przemieszczenia-2")},
    )
    assert drugi.status_code == 400, drugi.text
    assert "ma już dowód wywozu" in drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM dowod_wywozu_przemieszczenia") == 1


@pokrywa_mutacje("zapisz_stawke_przemieszczenia")
@JDG
def test_stawka_krajowa_przemieszczenia_na_stronie_zapisuje_sie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)
    assert klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji)).status_code == 200


    odp = klient.post(
        "/faktury-zakup/przemieszczenie/stawka",
        data={
            **_podstawa(csrf_sesji, "token-stawka-przemieszczenia"),
            "numer": "WEW/2027/0001",
            "stawka_vat": "23",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Zapisano stawkę krajową 23 % dla przemieszczenia WEW/2027/0001." in odp.text
    assert wiersz(ustawienia, "SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie") == ("23",)

    zla = klient.post(
        "/faktury-zakup/przemieszczenie/stawka",
        data={
            **_podstawa(csrf_sesji, "token-stawka-przemieszczenia-zla"),
            "numer": "WEW/2027/0001",
            "stawka_vat": "7",
        },
    )
    assert zla.status_code == 400, zla.text
    assert wiersz(ustawienia, "SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie") == ("23",)


@pokrywa_mutacje("zapisz_call_off", "powrot_call_off", "anuluj_call_off", "anuluj_zdarzenie_call_off")
@JDG
def test_anulowanie_powrotu_i_wysylki_na_stronie_zostaje_w_bazie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2028, 6, 1))
    oznacz_profil_vat(baza_ksiegowa)
    assert _zapisz_call_off_na_stronie(klient, csrf_sesji, "token-anuluj-call-off-dodaj").status_code == 200
    powrot = klient.post(
        "/faktury-zakup/call-off/powrot",
        data={
            **_podstawa(csrf_sesji, "token-anuluj-call-off-powrot"),
            "call_off_id": "1",
            "data": "2027-08-15",
            "wartosc": "4000,00",
        },
    )
    assert powrot.status_code == 200, powrot.text

    zdarzenie = klient.post(
        "/faktury-zakup/call-off/anuluj-zdarzenie",
        data={
            **_podstawa(csrf_sesji, "token-anuluj-zdarzenie"),
            "zdarzenie_id": "1",
            "powod": "zła kwota",
            "potwierdzenie": "ANULUJ ZDARZENIE 1",
        },
    )
    assert zdarzenie.status_code == 200, zdarzenie.text
    assert "Anulowano zdarzenie 1" in zdarzenie.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_call_off_zdarzenie") == ("zła kwota",)

    wysylka = klient.post(
        "/faktury-zakup/call-off/anuluj",
        data={
            **_podstawa(csrf_sesji, "token-anuluj-call-off"),
            "call_off_id": "1",
            "powod": "zły nabywca",
            "potwierdzenie": "ANULUJ WYSYŁKA 1",
        },
    )
    assert wysylka.status_code == 200, wysylka.text
    assert "Anulowano wysyłkę call-off 1" in wysylka.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_call_off") == ("zły nabywca",)
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_call_off WHERE anulowany_powod IS NULL") == 0


# --- odmowa zwalnia token, zapis wymienia token (C243#1, C243#2) -----------


@JDG
def test_faktura_zagraniczna_po_odmowie_bez_kursu_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Odmowa usługi (EUR bez kursu NBP) pada przed zapisem faktury, więc zwalnia token: poprawka tym samym
    tokenem zapisuje fakturę raz. Ręcznie: 180,00 EUR × 4,3100 = 775,80 zł koszt, VAT 23 % = 178,43 zł."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    odmowa = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji, kurs_nbp="", tabela_nbp=""))

    assert odmowa.status_code == 400, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 0

    poprawka = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji))
    assert poprawka.status_code == 200, poprawka.text
    assert "Koszt w KPiR: 775.80 zł." in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 1
    assert wiersz(ustawienia, "SELECT k_29, k_30 FROM rejestr_vat_import_uslug") == ("775.80", "178.43")


@pokrywa_mutacje("zapisz_przemieszczenie")
@JDG
def test_przemieszczenie_po_odmowie_wartosci_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Pusta wartość WDT to odmowa usługi przed zapisem, która zwalnia token: poprawiony formularz tym samym tokenem
    zapisuje przemieszczenie, a nie wraca odmowa."""
    oznacz_profil_vat(baza_ksiegowa)
    odmowa = klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji, wartosc=""))
    poprawka = klient.post("/faktury-zakup/przemieszczenie", data=_dane_przemieszczenia(csrf_sesji))

    assert odmowa.status_code == 400, odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert "WEW/2027/0001" in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 1


@JDG
def test_faktura_zagraniczna_drugi_zapis_z_innymi_danymi_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Ten sam formularz z tym samym tokenem: druga faktura z innymi danymi to nowy zapis, a nie powtórka pierwszej
    (skrót danych w kluczu operacji). Ręcznie: 100,00 EUR × 4,3100 = 431,00 zł koszt."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    pierwszy = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji))
    assert pierwszy.status_code == 200, pierwszy.text
    drugi = klient.post(
        "/faktury-zakup/zagraniczna",
        data=_dane_zagraniczne(csrf_sesji, numer_faktury="DA-0002", kwota_netto="100,00", token_operacji=TOKEN),
    )
    assert drugi.status_code == 200, drugi.text
    assert "Koszt w KPiR: 431.00 zł." in drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 2


@JDG
def test_dokument_wewnetrzny_po_odmowie_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """C243#1: brak wyboru odliczenia to odmowa bez numeru; poprawka tym samym tokenem zapisuje dokument.
    Ręcznie: 500,00 zł × 23 % = 115,00 zł VAT należny."""
    odmowa = klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji, odliczenie=""))
    poprawka = klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji))

    assert odmowa.status_code == 400, odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny") == 1
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny") == ("500.00", "115.00")


@JDG
def test_dokument_wewnetrzny_drugi_zapis_z_innym_towarem_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Ten sam formularz z tym samym tokenem: drugi dokument z innym towarem to nowy zapis (skrót danych).
    Ręcznie: 300,00 zł × 23 % = 69,00 zł VAT należny."""
    pierwszy = klient.post("/faktury-zakup/dokument-wewnetrzny", data=_dane_wewnetrzne(csrf_sesji))
    assert pierwszy.status_code == 200, pierwszy.text

    drugi = klient.post(
        "/faktury-zakup/dokument-wewnetrzny",
        data=_dane_wewnetrzne(csrf_sesji, wartosc="300,00", token_operacji=TOKEN),
    )
    assert drugi.status_code == 200, drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_wewnetrzny") == 2
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny ORDER BY id DESC LIMIT 1") == ("300.00", "69.00")


@JDG
def test_odliczenie_importu_po_odmowie_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """C243#1: pusty wybór prawa do odliczenia to odmowa, która zwalnia token; poprawka tym samym tokenem ustawia
    „pełne”. Ręcznie: 775,80 zł netto importu, VAT 23 % = 178,43 zł w K_43."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zmien_baze(ustawienia, "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL WHERE zrodlo = 'poza_ksef'")
    dane = {**_podstawa(csrf_sesji, "token-odliczenie-importu-4"), "faktura_id": "1", "odliczenie": ""}

    odmowa = klient.post("/faktury-zakup/zagraniczna-odliczenie", data=dane)
    poprawka = klient.post("/faktury-zakup/zagraniczna-odliczenie", data={**dane, "odliczenie": "pelne"})

    assert odmowa.status_code == 400, odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = 1") == ("pelne",)
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == ("pelne", "775.80", "178.43")


@JDG
def test_odliczenie_importu_z_data_zaplaty_dwa_wyslania_zapisuja_raz(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Data zapłaty dopisana na stronie idzie tą samą funkcją co CLI. Ten sam formularz z tym samym tokenem wysłany
    dwa razy zapisuje datę raz: składnik skrótu danych obejmuje pole daty, a powtórka dostaje wynik pierwszego wysłania."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zmien_baze(
        ustawienia,
        "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL, data_zaplaty = NULL WHERE zrodlo = 'poza_ksef'",
    )
    dane = {
        **_podstawa(csrf_sesji, "token-odliczenie-importu-zaplata"),
        "faktura_id": "1",
        "odliczenie": "pelne",
        "data_zaplaty": "2026-09-08",
    }

    pierwsze = klient.post("/faktury-zakup/zagraniczna-odliczenie", data=dane)
    powtorka = klient.post("/faktury-zakup/zagraniczna-odliczenie", data=dane)

    assert pierwsze.status_code == 200, pierwsze.text
    assert powtorka.status_code == 200, powtorka.text
    assert wiersz(ustawienia, "SELECT data_zaplaty FROM faktura_zakupu WHERE id = 1") == ("2026-09-08",)
    assert wiersz(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_zaplata_ustawiona'"
    ) == (1,)
    # Ponowne wysłanie nie dopisuje drugiego wpisu odliczenia: token zwraca wynik pierwszego zapisu.
    assert wiersz(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_import_uslug_odliczenie'"
    ) == (1,)


@JDG
def test_odliczenie_importu_zmiana_kwot_w_zlozonym_jpk_pokazuje_zdanie_na_stronie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Zmiana „pełne” na „brak” zmienia K_42/K_43 w okresie września 2026, za który złożono JPK. Strona pokazuje
    zdanie o korekcie tak samo jak CLI. Ręcznie: 775,80 zł netto, VAT 23 % = 178,43 zł, ten VAT wypada z K_43."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    _zmien_baze(
        ustawienia,
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')",
    )

    odp = klient.post(
        "/faktury-zakup/zagraniczna-odliczenie",
        data={
            **_podstawa(csrf_sesji, "token-odliczenie-importu-zlozony-jpk"),
            "faktura_id": "1",
            "odliczenie": "brak",
            "rodzaj": "poprawa-bledu",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "JPK za 2026-09 jest już złożony albo wysłany" in odp.text
    assert wiersz(ustawienia, "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup") == ("brak", None, None)


@pokrywa_mutacje("uzupelnij_adres_dostawcy_zakupu")
@JDG
def test_adres_dostawcy_po_odmowie_przyjmuje_poprawke(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """C243#1 i C243#2: adres z samych spacji to odmowa (token zostaje wolny), poprawka tym samym tokenem zapisuje
    adres, a formularz zostaje przy tym tokenie."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    assert klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji)).status_code == 200
    # Dostawca z Irlandii bez adresu nie zapisze się przez formularz (`zakupy_zagraniczne`), więc scena zeruje adres
    # w bazie: tak wygląda faktura zapisana bez adresu, którą uzupełnia dopiero ta usługa.
    _zmien_baze(ustawienia, "UPDATE faktura_zakupu SET sprzedawca_adres = NULL WHERE id = 1")
    dane = {**_podstawa(csrf_sesji, "token-adres-dostawcy-0123456789"), "faktura_id": "1"}

    odmowa = klient.post("/faktury-zakup/zagraniczna-adres", data={**dane, "adres": " "})
    poprawka = klient.post("/faktury-zakup/zagraniczna-adres", data={**dane, "adres": "Main Street 1, Dublin"})

    assert odmowa.status_code == 400, odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT sprzedawca_adres FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == (
        "Main Street 1, Dublin",
    )
    assert 'name="token_operacji"' not in poprawka.text


@JDG
def test_pobranie_po_zakonczeniu_daje_nowy_token_a_kolejne_pobranie_jest_nowym_zadaniem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    """C243#2: token pobrania wraca przez hx-swap-oob dopiero po zakończeniu zadania. W toku formularz trzyma token,
    więc ponowny klik trafia w to samo zadanie. Po `zakonczone` pobranie z pustą datą to nowe zadanie."""

    def adapter(cfg, conn, *, kontekst, srodowisko, od_daty=None, client=None):
        return WynikPull(
            srodowisko=srodowisko,
            okno_od=datetime(2026, 9, 1, tzinfo=timezone.utc),
            okno_do=datetime(2026, 10, 1, tzinfo=timezone.utc),
            nowe=[],
            kwarantanna=[],
            juz_znane_pominiete=0,
        )

    monkeypatch.setattr(polecenia, "wykonaj_ksef_pull", adapter)
    pierwszy = klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji), "od_daty": ""})
    assert pierwszy.status_code == 200, pierwszy.text
    assert 'id="tok-pull"' not in pierwszy.text
    assert "?odnow=tok-pull" in pierwszy.text

    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None
    (token_zadania,) = wiersz(ustawienia, "SELECT token_operacji FROM kolejka_zadan WHERE rodzaj = 'ksef_pull'")
    odp = klient.get(f"/zadania/{token_zadania}?odnow=tok-pull")
    assert odp.status_code == 200, odp.text
    znacznik = 'id="tok-pull" name="token_operacji" value="'
    assert znacznik in odp.text and 'hx-swap-oob="true"' in odp.text
    nowy_token = odp.text.split(znacznik, 1)[1].split('"', 1)[0]
    assert nowy_token != TOKEN

    drugie = klient.post("/faktury-zakup/pobierz", data={**_podstawa(csrf_sesji, nowy_token), "od_daty": ""})
    assert drugie.status_code == 200, drugie.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'ksef_pull'") == 2


def test_oba_przyciski_kursu_nbp_na_zakupie_odswiezaja_token(klient, csrf_sesji, baza_ksiegowa):
    """C243#3: PIT i VAT dzielą pole `token_kurs_nbp`, a kolejka odmawia drugiego zlecenia tym samym tokenem z innym
    dniem albo walutą (409). Oba przyciski dostają więc `data-nowy-token-kurs`, żeby `ui.js` podstawił nowy token po
    każdej odpowiedzi. Bez atrybutu drugi klik trafia w konflikt, którego ekran nie pokazuje."""
    html = klient.get("/faktury-zakup?rok=2026").text
    przyciski = re.findall(r'<button[^>]*hx-post="/faktury-zakup/kurs-nbp"[^>]*>', html)
    assert len(przyciski) == 2, przyciski
    assert all("data-nowy-token-kurs" in przycisk for przycisk in przyciski)


def test_kazdy_cel_wyniku_na_ekranach_zakupu_ma_aria_live():
    """C233#1 i C250#3: odmowa 4xx trafia przez `ui.js` tylko do celu z `aria-live`, a inny cel zostaje bez śladu.
    Każdy `hx-target` na obu ekranach zakupu musi być takim celem. Sprawdzamy szablony, nie stronę, bo część celów
    siedzi za warunkami toru księgowego i stanu faktury, a strona w teście ich nie pokaże."""
    katalog = Path(eliczydlo.__file__).parent / "web" / "szablony" / "faktury"
    for nazwa in ("zakup.html", "zakup_szczegoly.html"):
        szablon = (katalog / nazwa).read_text(encoding="utf-8")
        cele = set(re.findall(r'hx-target="#([\w-]+)"', szablon))
        assert cele, nazwa
        for cel in sorted(cele):
            assert re.search(rf'<[^>]*\bid="{cel}"[^>]*aria-live="polite"', szablon), (nazwa, cel)


@JDG
def test_wycofanie_dostawy_art17_na_stronie_bez_dostawy_to_odmowa_bez_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    oznacz_profil_vat(baza_ksiegowa)

    odp = klient.post(
        "/faktury-zakup/dostawa-art17/wycofaj",
        data={
            **_podstawa(csrf_sesji, "token-wycofaj-dostawe-art17"),
            "faktura_id": "999",
            "data_storna": "2026-11-03",
            "powod": "pomyłka",
            "potwierdzenie": "ANULUJ DOSTAWĘ ART17 999",
        },
    )

    assert odp.status_code == 400, odp.text
    assert "dostawą z art. 17" in odp.text


@JDG
def test_wycofanie_dostawy_art17_po_odmowie_przyjmuje_poprawke_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Formularz trzyma jeden token, a o nowym zapisie decyduje skrót danych. Odmowa niczego nie zapisuje, więc
    poprawione id z tym samym tokenem wykonuje się, a nie powtarza pierwszej odmowy."""
    oznacz_profil_vat(baza_ksiegowa)
    dane = {
        **_podstawa(csrf_sesji, "token-wycofaj-dostawe-art17-0002"),
        "faktura_id": "999",
        "data_storna": "2026-11-03",
        "powod": "pomyłka",
        "potwierdzenie": "ANULUJ DOSTAWĘ ART17 999",
    }

    pierwsza = klient.post("/faktury-zakup/dostawa-art17/wycofaj", data=dane)
    poprawione = {**dane, "faktura_id": "998", "potwierdzenie": "ANULUJ DOSTAWĘ ART17 998"}
    druga = klient.post("/faktury-zakup/dostawa-art17/wycofaj", data=poprawione)

    assert pierwsza.status_code == 400, pierwsza.text
    assert druga.status_code == 400, druga.text
    assert "id=998" in druga.text


@JDG
def _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa) -> None:
    """Zakup z art. 17 od dostawcy z Niemiec, netto 10 000,00 zł, jako faktura id 1, z zasianym KPiR."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    dostawa = _dane_zagraniczne(
        csrf_sesji,
        numer_faktury="DE-0001",
        nazwa_dostawcy="Dostawca Rhein GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05",
        data_zaplaty="2026-10-20",
        waluta="PLN",
        kwota_netto="10000,00",
        kurs_nbp="",
        tabela_nbp="",
        kurs_vat="",
        tabela_vat="",
        towar_art17="tak",
        stawka_vat="23",
        oswiadczenie_art17="tak",
    )
    assert klient.post("/faktury-zakup/zagraniczna", data=dostawa).status_code == 200


@pokrywa_mutacje("wycofaj_zakup_poza_ksef")
@JDG
def test_wycofanie_dostawy_art17_bez_potwierdzenia_nic_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Brak albo zła fraza `ANULUJ DOSTAWĘ ART17 <id>` to odmowa przed zapisem: wiersz rejestru VAT i KPiR zostają
    bez zmian, a token nie jest zużyty."""
    _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    for proba, potwierdzenie in enumerate(("", "ANULUJ DOSTAWĘ ART17 2", "ANULUJ 1"), start=1):
        odp = klient.post(
            "/faktury-zakup/dostawa-art17/wycofaj",
            data={
                **_podstawa(csrf_sesji, f"token-wycofaj-bez-potwierdzenia-{proba}"),
                "faktura_id": "1",
                "data_storna": "2026-11-03",
                "powod": "pomyłka",
                "potwierdzenie": potwierdzenie,
            },
        )
        assert odp.status_code == 400, odp.text

    assert wiersz(ustawienia, "SELECT anulowany_powod, anulowano_data FROM rejestr_vat_dostawa_art17") == (None, None)
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed


@pokrywa_mutacje("wycofaj_zakup_poza_ksef")
@JDG
def test_wycofanie_dostawy_art17_wyslane_dwa_razy_stornuje_raz(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Podwójne kliknięcie: drugie wysłanie tych samych danych z tym samym tokenem to powtórka wyniku pierwszego,
    bez nowego zapisu. Zmiana danych to nowy klucz zapisu: ten sam token idzie do usługi, która odmawia, bo dostawa jest
    już wycofana. Ile wpisów KPiR dokłada storno, liczymy przed wycofaniem, a nie z góry."""
    _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    dane = {
        **_podstawa(csrf_sesji, "token-wycofaj-dostawe-art17-0003"),
        "faktura_id": "1",
        "data_storna": "2026-11-03",
        "powod": "pomyłka",
        "potwierdzenie": "ANULUJ DOSTAWĘ ART17 1",
    }

    pierwsze = klient.post("/faktury-zakup/dostawa-art17/wycofaj", data=dane)
    drugie = klient.post("/faktury-zakup/dostawa-art17/wycofaj", data=dane)
    zmienione = klient.post("/faktury-zakup/dostawa-art17/wycofaj", data={**dane, "powod": "inny powód"})

    assert pierwsze.status_code == 200, pierwsze.text
    assert drugie.status_code == 200, drugie.text
    assert "nic nie zapisano drugi raz" in drugie.text
    assert "jest już wycofana" in zmienione.text, zmienione.text
    assert wiersz(ustawienia, "SELECT anulowany_powod, anulowano_data FROM rejestr_vat_dostawa_art17") == (
        "pomyłka",
        "2026-11-03",
    )
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed + 1


@JDG
def test_wycofana_dostawa_ma_znacznik_w_wierszu_listy_zakupow(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Po wycofaniu wiersz listy zakupów zostaje z numerem faktury, a w polu stanu stoi „wycofana”."""
    _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/faktury-zakup/dostawa-art17/wycofaj",
        data={
            **_podstawa(csrf_sesji, "token-wycofaj-dostawe-art17-lista"),
            "faktura_id": "1",
            "data_storna": "2026-11-03",
            "powod": "pomyłka",
            "potwierdzenie": "ANULUJ DOSTAWĘ ART17 1",
        },
    )
    assert odp.status_code == 200, odp.text

    strona = klient.get("/faktury-zakup?rok=2026").text
    wiersze = [w for w in re.findall(r"<tr\b.*?</tr>", strona, re.S) if "DE-0001" in w]
    assert len(wiersze) == 1 and "wycofana" in wiersze[0], wiersze


# --- wyłączenie z art. 13 ust. 4: powrót i ustanie (ta sama droga co okno i CLI) ----------------


def _wylaczenie_w_2027(klient, csrf: str, baza, ustawienia) -> None:
    """Wyłączenie wyjazdu 10.02.2027 bez daty powrotu; numer WEW/2027/0001."""
    oznacz_profil_vat(baza)
    odp = klient.post(
        "/faktury-zakup/przemieszczenie",
        data=_dane_przemieszczenia(
            csrf,
            rodzaj="wylaczenie",
            kraj="DE",
            nr_vat_ue="",
            wartosc="5000,00",
            punkt="6",
            data="2027-02-10",
            opis="Pompa hydrauliczna",
            ilosc="1 szt.",
        ),
    )
    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT rodzaj, data_powrotu FROM rejestr_vat_przemieszczenie") == ("wylaczenie", None)


@pokrywa_mutacje("zamknij_wylaczenie")
@JDG
def test_powrot_wylaczenia_zapisuje_date_powrotu_i_drugi_powrot_odmawia(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    """Skutek w bazie: wiersz wyłączenia dostaje `data_powrotu` z formularza. Drugi powrót tego wyłączenia to odmowa
    (400) i wiersz zostaje z pierwszą datą."""
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    _wylaczenie_w_2027(klient, csrf_sesji, baza_ksiegowa, ustawienia)

    powrot = klient.post(
        "/faktury-zakup/wylaczenie/powrot",
        data={**_podstawa(csrf_sesji, "token-powrot-wylaczenia-0001"), "dowod": "WEW/2027/0001", "data": "2027-03-20"},
    )
    assert powrot.status_code == 200, powrot.text
    assert wiersz(ustawienia, "SELECT data_powrotu FROM rejestr_vat_przemieszczenie") == ("2027-03-20",)

    drugi = klient.post(
        "/faktury-zakup/wylaczenie/powrot",
        data={**_podstawa(csrf_sesji, "token-powrot-wylaczenia-0002"), "dowod": "WEW/2027/0001", "data": "2027-03-25"},
    )
    assert drugi.status_code == 400, drugi.text
    assert wiersz(ustawienia, "SELECT data_powrotu FROM rejestr_vat_przemieszczenie") == ("2027-03-20",)


@pokrywa_mutacje("ustanie_wylaczenia")
@JDG
def test_ustanie_wylaczenia_zapisuje_wdt_z_obowiazkiem_i_drugie_ustanie_odmawia(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna, monkeypatch
):
    """Skutek w bazie: ustanie daje wiersz WDT z art. 13 ust. 5, z okresem dnia ustania, kwotą wyłączenia
    i powiązaniem z wyłączeniem. Drugie ustanie tego samego wyłączenia to odmowa (400) bez nowego WDT."""
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 6, 1))
    _wylaczenie_w_2027(klient, csrf_sesji, baza_ksiegowa, ustawienia)

    ustanie = klient.post(
        "/faktury-zakup/wylaczenie/ustanie",
        data={
            **_podstawa(csrf_sesji, "token-ustanie-wylaczenia-0001"),
            "dowod": "WEW/2027/0001",
            "data": "2027-03-10",
            "nr_vat_ue": "DE123456789",
        },
    )
    assert ustanie.status_code == 200, ustanie.text
    assert wiersze(ustawienia, "SELECT rodzaj, okres, podstawa, wylaczenie_id, k_21 FROM rejestr_vat_przemieszczenie ORDER BY id") == [
        ("wylaczenie", "2027-02", "art. 13 ust. 4 pkt 6", None, None),
        ("wdt", "2027-03", "art. 13 ust. 5", 1, "5000.00"),
    ]

    drugie = klient.post(
        "/faktury-zakup/wylaczenie/ustanie",
        data={
            **_podstawa(csrf_sesji, "token-ustanie-wylaczenia-0002"),
            "dowod": "WEW/2027/0001",
            "data": "2027-03-11",
            "nr_vat_ue": "DE123456789",
        },
    )
    assert drugie.status_code == 400, drugie.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_przemieszczenie") == 2


@JDG
def test_podwojne_wyslanie_tych_samych_danych_zapisuje_raz(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Podwójne kliknięcie: ten sam formularz z tym samym tokenem i tymi samymi danymi. Drugie wysłanie to powtórka
    wyniku pierwszego, nie drugi wpis. Ręcznie: jedna faktura 100,00 EUR, koszt 431,00 zł, jeden wiersz."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")

    pierwszy = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji))
    drugi = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji))

    assert pierwszy.status_code == 200, pierwszy.text
    assert drugi.status_code == 200, drugi.text
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'") == 1


@pokrywa_mutacje("wycofaj_zakup_poza_ksef")
@JDG
def test_wycofanie_dostawy_w_innym_roku_wymaga_zaznaczenia_na_stronie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Storno w 2027 r. dostawy z zakupu w 2026 r. odmawia bez zaznaczonego pola `potwierdzam_inny_rok`, a odmowa niczego
    nie zapisuje. Z zaznaczeniem wycofanie idzie."""
    _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa)
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    dane = {
        "faktura_id": "1",
        "data_storna": "2027-01-05",
        "powod": "pomyłka",
        "potwierdzenie": "ANULUJ DOSTAWĘ ART17 1",
    }

    odmowa = klient.post(
        "/faktury-zakup/dostawa-art17/wycofaj", data={**dane, **_podstawa(csrf_sesji, "token-inny-rok-bez-pola")}
    )

    assert odmowa.status_code == 400, odmowa.text
    assert "inny rok" in odmowa.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == (None,)

    zgoda = klient.post(
        "/faktury-zakup/dostawa-art17/wycofaj",
        data={**dane, **_podstawa(csrf_sesji, "token-inny-rok-z-polem"), "potwierdzam_inny_rok": "tak"},
    )

    assert zgoda.status_code == 200, zgoda.text
    assert wiersz(ustawienia, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") != (None,)


@pokrywa_mutacje("korekta_importu_uslug_zagranicznego")
@JDG
def test_korekta_importu_uslug_z_formularza_zapisuje_note_i_nie_rusza_pierwotnej(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Import 180,00 EUR po kursie 4,3100 (775,80 zł), nota -18,00 EUR otrzymana tego dnia, przyczyna „pozostałe”.
    Ręcznie: nota w złotych to −18 × 4,31 = −77,58 zł; pierwotna zostaje 775,80 zł."""
    # Zakup w KPiR wymaga remanentu początkowego roku (`kpir.remanent_wymagany`), jak w pozostałych testach JDG.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    odp_zakupu = klient.post("/faktury-zakup/zagraniczna", data=_dane_zagraniczne(csrf_sesji))
    assert odp_zakupu.status_code == 200, odp_zakupu.text

    odp = klient.post(
        "/faktury-zakup/zagraniczna-korekta",
        data={
            **_podstawa(csrf_sesji, "token-korekta-importu-1"),
            "faktura_id": "1",
            "numer": "DA-NOTA-WEB",
            "data_wystawienia": "2026-09-08",
            "data_otrzymania": "2026-09-08",
            "data_przyczyny": "2026-09-08",
            "przyczyna_korekty": "pozostale",
            "kwota_netto_roznicy": "-18,00",
        },
    )

    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia,
        "SELECT netto, netto_pln, koryguje_faktura_zakupu_id FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id IS NOT NULL",
    ) == ("-18.00", "-77.58", 1)
    assert wiersz(ustawienia, "SELECT netto_pln FROM faktura_zakupu WHERE id = 1") == ("775.80",)
@pokrywa_mutacje("wycofaj_zakup_poza_ksef")
@JDG
def test_trasa_importu_uslug_odmawia_dostawy_i_podaje_polecenie_dostawy(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Trasa importu usług na fakturze dostawy z art. 17 odmawia przed zapisem i podaje polecenie dostawy. Trasa przekazuje
    rodzaj importu, a ta sama usługa co CLI i okno pilnuje zgodności rodzaju z fakturą."""
    _zapisz_dostawe_art17_zagraniczna(klient, csrf_sesji, ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/faktury-zakup/import-uslug/wycofaj",
        data={
            **_podstawa(csrf_sesji, "token-wycofaj-import-na-dostawie"),
            "faktura_id": "1",
            "data_storna": "2026-11-03",
            "powod": "pomyłka",
            "potwierdzenie": "ANULUJ IMPORT USŁUG 1",
        },
    )

    assert odp.status_code == 400, odp.text
    assert "dostawa-art17-anuluj" in tekst_widoczny(odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE anulowany_powod IS NOT NULL") == 0


def test_sekcja_importu_uslug_na_stronie_mowi_te_same_skutki_co_art_17(klient, csrf_sesji, baza_ksiegowa):
    """Sekcja wycofania importu usług wymienia te same skutki co sekcja art. 17: nadwyżkę do przychodu w kol. 10,
    rozpinanie zapłat z wyciągu z różnicą kursową i zapłaty gotówkowe, które zostają przy fakturze, oraz odmowę przy zamkniętym miesiącu."""
    tekst = tekst_widoczny(klient.get("/faktury-zakup?rok=2026").text)
    art17 = tekst[tekst.index("Wycofanie dostawy z art. 17"):tekst.index("Wycofanie importu usług")]
    importu = tekst[tekst.index("Wycofanie importu usług"):tekst.index("Anulowanie przemieszczenia i magazynu call-off")]

    for fraza in (
        "przychodu w kol. 10",
        "rozpinane",
        "różnica kursowa",
        "Zapłaty gotówkowe bez rachunku zostają przy fakturze",
        "zamknięty",
    ):
        assert fraza in art17, fraza
        assert fraza in importu, fraza
