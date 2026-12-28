"""Plik XML zeznania PIT-36L na stronie.

`POST /podatki/pit36l-xml` woła ten sam adapter co okno i CLI
(`zapisz_xml_pit36l`), zapisuje plik w `20_BIEZACE/<rok>/deklaracje/` i
pokazuje wydruk kontrolny z SHA-256; `POST /podatki/pit36l-xml/pobierz` oddaje
plik. Odmowa domeny to 409 z jednym zdaniem, bez danych osobowych podatnika.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import pit36l_roczny
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.web.podsumowania_zadan import NIE_JEST_ZLOZENIEM
from tests.conftest import oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, kontekst, tekst_strony, uruchom_cli, wiersze, zasiej_przychod


def _zasiej_rok(ustawienia, baza) -> None:
    """Profil liniowy od 2026 (kod urzędu 0202) i przychód roku: bez profilu PIT-36L odmawia."""
    oznacz_profil_vat(baza, kod_urzedu_skarbowego="0202")
    zasiej_przychod(ustawienia.cfg, baza, rok_kompletny=True)


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


ADRES = "ul. Testowa 1, 00-001 Testowo"


@pytest.fixture
def adres_w_configu() -> bool:
    """Test odmowy podstawia `False` parametryzacją (jak `forma_prawna`)."""
    return True


@pytest.fixture
def podmiot_web(podmiot_web: Path, adres_w_configu: bool) -> Path:
    """Config podmiotu piaskownicy z adresem zamieszkania (klucz wymagany
    przez zeznanie; procedura startu zostawia go do uzupełnienia)."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    assert "adres_zamieszkania" not in tekst
    if adres_w_configu:
        tekst = tekst.replace("[podatnik]", f'[podatnik]\nadres_zamieszkania = "{ADRES}"', 1)
        podmiot_web.write_bytes(tekst.encode("utf-8"))
    return podmiot_web


def _sekcja_wyniku(odp) -> str:
    """Treść karty z wynikiem (bez nagłówka strony, który pokazuje NIP firmy)."""
    poczatek = odp.text.index('<section id="plik-xml-pit36l"')
    return odp.text[poczatek : odp.text.index("</section>", poczatek)]


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


@pokrywa_mutacje("zapisz_xml_pit36l")
def test_plik_xml_jest_bajt_w_bajt_taki_jak_z_cli_a_strona_pokazuje_wydruk_i_sha256(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _zasiej_rok(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "| P_28 |" in tekst and ADRES in tekst
    assert polecenia.ZDANIE_WYSYLKA_XML_PIT36L in tekst

    # Ten sam plik i ten sam wydruk co w wierszu poleceń.
    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "pit36l-xml", "--rok", "2026")
    assert kod == 0, wyjscie
    assert plik.read_bytes() and hashlib.sha256(plik.read_bytes()).hexdigest() == sha
    assert f"SHA-256: {sha}" in wyjscie
    assert "| P_28 |" in wyjscie and f"Zapisano: {plik}" in wyjscie


@pokrywa_mutacje("zapisz_xml_pit36l")
def test_wydruk_z_danymi_osobowymi_nie_trafia_do_bazy_kont(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, web_db
):
    """Wynik nie idzie do `operacje.jednorazowo`, więc `web.db` nie dostaje
    ani wydruku, ani imienia, nazwiska, adresu i daty urodzenia. NIP jest tam
    z natury (`entity_id` sesji), więc sprawdzamy, że POST nie dołożył go
    ani razu więcej."""
    _zasiej_rok(ustawienia, baza_ksiegowa)
    nip = ustawienia.cfg.firma_nip
    przed = "\n".join(web_db.iterdump())

    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026").status_code == 200

    po = "\n".join(web_db.iterdump())
    assert web_db.execute("SELECT count(*) FROM token_operacji").fetchone()[0] == 0
    assert po.count(nip) == przed.count(nip)
    for dana in (ustawienia.cfg.podatnik_imie, ustawienia.cfg.podatnik_nazwisko, ADRES, "1990-01-01", "P_28"):
        assert dana and dana not in po
    # Skutek: dane osobowe są w zapisanym pliku, a nie w bazie kont.
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert ustawienia.cfg.podatnik_nazwisko.encode("utf-8") in plik.read_bytes()


def test_pobranie_oddaje_zapisany_plik_i_odmawia_przy_innym_sha256(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026").status_code == 200
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml/pobierz", rok="2026", sha256=sha)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert "2026-pit36l.xml" in odp.headers["content-disposition"]
    assert odp.headers["content-type"].startswith("application/xml")
    assert odp.content == plik.read_bytes()

    inny = _post(klient, csrf_sesji, "/podatki/pit36l-xml/pobierz", rok="2026", sha256="0" * 64)
    assert inny.status_code == 409
    assert "inny SHA-256" in tekst_strony(inny) and sha in tekst_strony(inny)
    assert inny.headers["content-type"].startswith("text/html")


def test_odmowa_domeny_to_409_z_nazwa_klucza_i_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Rok kompletny, ale rok bez wzoru (2027) → odmowa z powodem, bez pliku."""
    _zasiej_rok(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2027")

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "Plik XML nie powstał" in tekst and "2027" in tekst
    assert polecenia.ZDANIE_WYSYLKA_XML_PIT36L in tekst
    assert "Wyślij ten plik do bramki testowej" not in tekst
    assert not list((ustawienia.cfg.sciezka("biezace") / "2027").glob("**/*.xml"))


@pytest.mark.parametrize("adres_w_configu", [False])
def test_brak_klucza_configu_pokazuje_jego_nazwe_i_nie_zostawia_pliku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_rok(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 409
    assert "adres_zamieszkania" in tekst_strony(odp)
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_blad_schematu_nie_wypuszcza_danych_osobowych(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, monkeypatch):
    """Komunikat XSD potrafi cytować wartości z pliku; strona pokazuje tylko
    pierwszy wiersz, resztę zostawia wierszowi poleceń."""
    _zasiej_rok(ustawienia, baza_ksiegowa)

    def odmowa(*_args, **_kwargs):
        raise PodatkiError(
            "XML zeznania PIT-36L za 2026 nie przechodzi schematu x.xsd — plik nie powstał:\n"
            "  Element 'Nazwisko': 'Kowalewski-Testowy' nie jest dozwolone\n"
            "  Element 'NIP': '1122003017' zła wartość\n"
            "  Element 'DataUrodzenia': '1990-01-01' zła wartość"
        )

    monkeypatch.setattr(polecenia, "zapisz_xml_pit36l", odmowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 409
    wynik = _sekcja_wyniku(odp)
    for dana in ("Kowalewski-Testowy", "1122003017", "1990-01-01", ADRES, "Testowy"):
        assert dana not in wynik
    assert "nie przechodzi schematu" in wynik
    assert "podatki pit36l-xml" in wynik


def test_notatka_uslugi_o_nieaktualnym_pliku_jest_na_stronie(klient, csrf_sesji, monkeypatch):
    """Po odmowie usługa zmienia nazwę poprzedniego pliku na `.nieaktualny` i
    dopisuje o tym notatkę do wyjątku (`add_note`); właściciel ma ją zobaczyć."""

    def odmowa(*_args, **_kwargs):
        blad = PodatkiError("Rok 2026 kończy się stratą.")
        blad.add_note("Poprzedni plik zmieniono na 2026-pit36l.xml.nieaktualny — nie składaj go.")
        raise blad

    monkeypatch.setattr(polecenia, "zapisz_xml_pit36l", odmowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "kończy się stratą" in tekst
    assert "2026-pit36l.xml.nieaktualny — nie składaj go." in tekst


def test_zle_wejscie_i_tylko_post(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="26").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", token="krotki", rok="2026").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml/pobierz", rok="2026", sha256="abc").status_code == 400
    # GET nie zapisuje niczego: trasy są tylko POST.
    assert klient.get("/podatki/pit36l-xml").status_code == 405


def test_przycisk_jest_na_ekranie_podatki_w_karcie_roczne(klient, csrf_sesji):
    odp = klient.get("/podatki?okres=2026-09&rok=2026&karta=roczne")

    assert odp.status_code == 200
    assert re.search(r'action="/podatki/pit36l-xml(?:\?[^"]*)?"', odp.text)
    assert "Plik XML PIT-36L za rok 2026" in tekst_strony(odp)
    assert polecenia.ZDANIE_WYSYLKA_XML_PIT36L in tekst_strony(odp)


def test_strata_z_lat_ubieglych_odliczona_w_zeznaniu_jest_w_pliku_i_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Strata z 2025 odliczona w 2026 (art. 9 ust. 3): poz. 38 i 39 wzoru 21 trafiają
    do pliku, a strona pokazuje ten sam plik co CLI. Ręcznie: dochód 2026 to 80 000 zł,
    odliczenie 50 000 zł (połowa straty 100 000 zł), podstawa 80 000 - 50 000 = 30 000 zł."""
    oznacz_profil_vat(baza_ksiegowa, kod_urzedu_skarbowego="0202")
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True, kwota="80000.00")
    strata_id = polecenia.dodaj_strate(
        ustawienia.cfg,
        baza_ksiegowa,
        rok_powstania=2025,
        kwota="100000,00",
        odliczono_przed="0",
        jednorazowe_przed_programem="nie",
        uwagi=None,
        kontekst=kontekst(),
    )
    polecenia.odlicz_strate(
        ustawienia.cfg,
        baza_ksiegowa,
        strata_id=strata_id,
        rok=2026,
        kwota="50000,00",
        jednorazowe=False,
        kontekst=kontekst(),
    )

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    xml = plik.read_bytes()
    assert re.search(rb"<P_39>50000(\.00)?</P_39>", xml)
    assert "pozarolnicza działalność gospodarcza".encode("utf-8") in xml
    assert hashlib.sha256(xml).hexdigest() in tekst_strony(odp)
    assert polecenia.ZDANIE_WYSYLKA_XML_PIT36L in tekst_strony(odp)


# --- wysyłka testowa wygenerowanego pliku ---


def _formularz_wysylki(odp) -> dict[str, str]:
    """Pola ukrytego formularza „Wyślij ten plik do bramki testowej” z
    odpowiedzi strony; sam formularz, żeby nie złapać pól innych form."""
    poczatek = re.search(r'action="/podatki/edeklaracje/wyslij(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text).start()
    formularz = odp.text[poczatek : odp.text.index("</form>", poczatek)]
    # Pole tokenu ma `id` (podmiana przez hx-swap-oob), a `name` nie zawsze stoi zaraz po `type`.
    return dict(re.findall(r'<input type="hidden"(?: id="[^"]*")? name="(\w+)" value="([^"]*)"', formularz))


def test_po_wygenerowaniu_jest_przycisk_wysylki_testowej_z_plikiem_i_sha256_bez_kwoty(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026")

    assert odp.status_code == 200, odp.text
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    pola = _formularz_wysylki(odp)
    assert pola == {"csrf": csrf_sesji, "token_operacji": pola["token_operacji"], "rok": "2026", "plik": plik.name, "sha256": sha}
    assert len(pola["token_operacji"]) >= 32
    assert "Wyślij ten plik do bramki testowej" in tekst_strony(odp)
    assert NIE_JEST_ZLOZENIEM in tekst_strony(odp)
    assert 'hx-target="#wynik-wysylki-xml"' in odp.text and 'id="wynik-wysylki-xml"' in odp.text
    assert "kwota_przychodu" not in odp.text.replace("[jpk] kwota_przychodu_", "")
    assert 'type="password"' not in odp.text and 'name="kwota' not in odp.text


@pokrywa_mutacje("wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji")
def test_wysylka_z_dobrym_sha256_zleca_zadanie_z_plikiem_i_rokiem_bez_kwoty(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))

    odp = klient.post("/podatki/edeklaracje/wyslij", data=pola)

    assert odp.status_code == 200, odp.text
    assert "/zadania/" in odp.text
    zadania = wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan")
    assert len(zadania) == 1
    rodzaj, parametry, stan = zadania[0]
    assert (rodzaj, stan) == ("edeklaracje_wyslij_test_z_konfiguracji", "oczekuje")
    # Skrót z wydruku idzie do zadania kolejki: worker wysyła tylko bajty o tym skrócie.
    assert json.loads(parametry) == {"sciezka_xml": str(plik), "okres": "2026", "sha256": pola["sha256"]}
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]
    # Ponowne kliknięcie (ten sam token i parametry) to to samo zadanie, nie drugie.
    assert klient.post("/podatki/edeklaracje/wyslij", data=pola).status_code == 200
    assert len(wiersze(baza_ksiegowa, "SELECT token_operacji FROM kolejka_zadan")) == 1


def test_wysylka_z_innym_sha256_to_409_i_nic_nie_trafia_do_kolejki(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))

    # Plik zmieniony na dysku po wygenerowaniu (np. ponowny zapis z nowymi danymi).
    plik.write_bytes(plik.read_bytes() + b"\n")
    odp = klient.post("/podatki/edeklaracje/wyslij", data=pola)

    assert odp.status_code == 409
    assert "inny SHA-256" in tekst_strony(odp) and "nic nie wysłano" in tekst_strony(odp)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]

    # Ten sam skrót, którego plik już nie ma, jest odrzucany także przy pliku przywróconym do wzorca.
    inny = klient.post("/podatki/edeklaracje/wyslij", data={**pola, "sha256": "0" * 64})
    assert inny.status_code == 409
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_wysylka_z_zlym_sha256_albo_plikiem_spoza_listy_nic_nie_zleca(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))

    assert klient.post("/podatki/edeklaracje/wyslij", data={**pola, "sha256": "abc"}).status_code == 400
    assert klient.post("/podatki/edeklaracje/wyslij", data={**pola, "plik": "../config.toml"}).status_code == 404
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_wysylka_pliku_ktory_zniknal_po_wydruku_to_404_z_powodem_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))

    plik.unlink()
    odp = klient.post("/podatki/edeklaracje/wyslij", data=pola)

    assert odp.status_code == 404
    assert "Nie ma takiego pliku zeznania" in tekst_strony(odp) and not odp.text.lstrip().startswith("{")
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_plik_przemianowany_miedzy_lista_a_odczytem_to_404_a_nie_500(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))
    lista = polecenia.pliki_zeznan_edeklaracji(
        ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst()
    )
    monkeypatch.setattr(polecenia, "pliki_zeznan_edeklaracji", lambda *_a, **_k: lista)

    plik.rename(plik.with_name(plik.name + ".nieaktualny"))
    odp = klient.post("/podatki/edeklaracje/wyslij", data=pola)

    assert odp.status_code == 404
    assert "Nie ma takiego pliku zeznania" in tekst_strony(odp)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_odmowy_400_wysylki_to_fragment_z_powodem_nie_surowy_json(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    pola = _formularz_wysylki(_post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026"))

    odp = klient.post("/podatki/edeklaracje/wyslij", data={**pola, "sha256": "abc"})

    assert odp.status_code == 400
    assert "Zły skrót SHA-256" in tekst_strony(odp) and not odp.text.lstrip().startswith("{")


def _zloz_pit36l_2026(baza_ksiegowa) -> None:
    """Złożenie PIT-36L za 2026 w dzienniku: bez niego korekta nie ma czego korygować."""
    zlozenia_model.zapisz(
        baza_ksiegowa,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-20",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )


def test_korekta_bez_zlozenia_odmawia_bez_pliku(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa):
    _zasiej_rok(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026", korekta="1")

    assert odp.status_code == 409
    assert "złożonego zeznania" in tekst_strony(odp)
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()


def test_korekta_ze_zlozeniem_pisze_plik_obok_zlozonego_i_pobiera_ten_sam(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    _zloz_pit36l_2026(baza_ksiegowa)
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje"

    odp = _post(
        klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026", korekta="1", uzasadnienie=" Pomyłka w poz. 47 "
    )

    assert odp.status_code == 200, odp.text
    plik = katalog / "2026-pit36l_korekta.xml"
    assert plik.exists() and not (katalog / "2026-pit36l.xml").exists()
    assert "Cel złożenia: 2" in odp.text
    # Ukryte pola pobrania niosą ten sam cel i tekst, więc „Pobierz” oddaje ten sam plik.
    assert 'name="korekta" value="1"' in odp.text
    assert 'name="uzasadnienie" value="Pomyłka w poz. 47"' in odp.text
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    pobranie = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36l-xml/pobierz",
        rok="2026",
        sha256=sha,
        korekta="1",
        uzasadnienie="Pomyłka w poz. 47",
    )
    assert pobranie.status_code == 200
    assert "2026-pit36l_korekta.xml" in pobranie.headers["content-disposition"]


def test_korekta_nadplata_powyzej_progu_bez_uzasadnienia_odmawia(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, monkeypatch
):
    _zasiej_rok(ustawienia, baza_ksiegowa)
    _zloz_pit36l_2026(baza_ksiegowa)
    prawdziwe = pit36l_roczny.wylicz
    monkeypatch.setattr(
        pit36l_roczny,
        "wylicz",
        lambda c, rok, **k: dataclasses.replace(
            prawdziwe(c, rok, **k), kwota_do_doplaty=Decimal("-10000.01")
        ),
    )

    odp = _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026", korekta="1")

    assert odp.status_code == 409
    assert "art. 81 § 2b" in tekst_strony(odp)
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()


def test_znacznik_korekty_spoza_formularza_jest_odrzucony(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa):
    assert _post(klient, csrf_sesji, "/podatki/pit36l-xml", rok="2026", korekta="2").status_code == 400


def test_prog_uzasadnienia_na_stronie_pochodzi_z_uslugi(klient, csrf_sesji, monkeypatch):
    """Strona pisze próg z usługi w napisie pola: inna kwota z usługi, inny napis."""
    monkeypatch.setattr(
        polecenia, "pobierz_prog_uzasadnienia_korekty", lambda cfg, conn, *, kontekst: Decimal("12345.67")
    )

    odp = klient.get("/podatki?okres=2026-09&rok=2026&karta=roczne")

    assert odp.status_code == 200
    # Strona dzieli tysiące wąską spacją (U+202F), tak jak wszystkie kwoty na stronie.
    assert "ponad 12\u202f345,67 zł, art. 81 § 2b OP)" in odp.text
