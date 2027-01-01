"""Pierwsze uruchomienie, droga „nowa firma”: założenie firmy usługą `rdzen.firma_zaloz`.

Dane są fikcyjne. Pliki leżą w katalogu tymczasowym. Lista gotowych modułów jest pusta w produkcji,
więc testy, które mają zakładać firmę, ją uzupełniają.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from eliczydlo.strona import start
from eliczydlo.strona.aplikacja import NaglowkiIBledy
from eliczydlo.strona.firmy import firmy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.start import podlacz_start
from eliczydlo.strona.straze import Tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.gotowosc import podmien_gotowe

NIP = "1234563218"
DZIEN = date(2027, 1, 1)


def _dane(katalog: Path, **zmiany: str) -> dict[str, str]:
    dane = {
        "droga": "nowa",
        "nip": NIP,
        "nazwa": "Firma przykładowa",
        "forma": "JDG",
        "opodatkowanie": "SKALA",
        # JDG na skali ma dwie księgi, więc bez wyboru program odmawia przy polu Księga
        "ksiega": "KPIR",
        "vat": "ZWOLNIONY",
        "data_rozpoczecia": "2027-01-01",
        "katalog": str(katalog),
    }
    return {**dane, **zmiany}


def _ustawienia(tmp_path: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=tmp_path / "stan",
        zegar=Zegar(staly=datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA)),
    )


def _klient(ust: UstawieniaStrony, zakonczenia: list[int]) -> TestClient:
    aplikacja = FastAPI()
    # Jak w programie: wyjątek trasy zamienia na stronę „Błąd programu” przez NaglowkiIBledy, a odmowa czyta ustawienia z app.state
    aplikacja.state.ustawienia = ust
    aplikacja.add_middleware(NaglowkiIBledy)
    podlacz_start(aplikacja, ust, zakonczenia.append)
    return TestClient(aplikacja)


def _wpisy(ust: UstawieniaStrony) -> list[str]:
    return [wpis.id for wpis in firmy(ust)]


@pytest.fixture
def ust(tmp_path: Path) -> UstawieniaStrony:
    return _ustawienia(tmp_path)


@pytest.fixture
def zakonczenia(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    # Sesja i rama należą do innych kroków, więc tu zostaje zapis i wyjście strony
    monkeypatch.setattr(start, "csrf_tokenu", lambda _request: "token-testowy")
    monkeypatch.setattr(start, "zbuduj_rame", lambda _request, _ust, _k: Rama())
    return []


@pytest.fixture
def otwarte(monkeypatch: pytest.MonkeyPatch, zakonczenia: list[int]) -> list[str]:
    # Sesja otwiera firmę zapisaną w tej liście, więc test sprawdza, którą firmę pulpit dostaje
    monkeypatch.setattr(
        start,
        "tozsamosc",
        lambda _request: Tozsamosc(osoba="Test", firma_id="", csrf="token-testowy"),
    )
    wybrane: list[str] = []
    monkeypatch.setattr(start, "zmien_firme", lambda _request, firma_id: wybrane.append(firma_id))
    return wybrane


@pytest.fixture
def gotowe(monkeypatch: pytest.MonkeyPatch) -> None:
    # Produkcyjna lista gotowości jest pusta, więc zakładanie firmy w testach wymaga gotowych modułów
    podmien_gotowe(monkeypatch)


@pytest.fixture
def klient(ust: UstawieniaStrony, zakonczenia: list[int], otwarte: list[str]) -> TestClient:
    return _klient(ust, zakonczenia)


def test_nowa_firma_nie_ma_wartosci_domyslnych_poza_katalogiem(
    tmp_path: Path, klient: TestClient
) -> None:
    odpowiedz = klient.get("/pierwsze-uruchomienie")
    assert odpowiedz.status_code == 200
    sekcja = odpowiedz.text.split('id="droga-nowa"', 1)[1]
    # Program nie zakłada z góry formy, opodatkowania ani statusu VAT, a data też zostaje pusta
    assert "selected" not in sekcja
    assert 'name="data_rozpoczecia" value=""' in sekcja
    assert f'name="katalog" value="{tmp_path}"' in sekcja


def test_nowa_firma_nie_podpowiada_formy_podatku_ani_vat(tmp_path: Path, klient: TestClient, gotowe: None) -> None:
    odpowiedz = klient.get("/pierwsze-uruchomienie")
    assert odpowiedz.status_code == 200
    sekcja = odpowiedz.text.split('id="droga-nowa"', 1)[1]
    # Zdanie mówi, że wybór należy do człowieka, a żadna opcja formy, opodatkowania ani VAT nie jest zaznaczona z góry
    assert "Program nie podpowiada formy, opodatkowania ani statusu VAT. Wybierz je sam." in sekcja
    assert "checked" not in sekcja
    assert "selected" not in sekcja


def test_start_bez_configu_zamkniecie_i_ponowny_start_zakladaja_w_domyslnym_katalogu(
    tmp_path: Path, ust: UstawieniaStrony, gotowe: None, otwarte: list[str], zakonczenia: list[int]
) -> None:
    pierwszy = _klient(ust, zakonczenia)
    assert pierwszy.get("/pierwsze-uruchomienie").status_code == 200
    # Samo wejście na ekran nic nie zapisuje
    assert not (tmp_path / "config.toml").exists()
    assert _wpisy(ust) == []

    # Zamknięcie i ponowny start: nowa aplikacja na tych samych plikach
    ponowny = _klient(ust, zakonczenia)
    odpowiedz = ponowny.post(
        "/pierwsze-uruchomienie", data=_dane(tmp_path), follow_redirects=False
    )
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/"
    assert (tmp_path / "config.toml").is_file()
    assert _wpisy(ust) == [NIP]
    assert otwarte == [NIP]
    assert zakonczenia == []


@pytest.mark.parametrize(
    ("pole", "komunikat"),
    [
        ("forma", "Wybierz formę firmy."),
        ("opodatkowanie", "Wybierz opodatkowanie."),
        ("vat", "Wybierz status VAT."),
        ("data_rozpoczecia", "Podaj dzień rozpoczęcia firmy."),
        ("katalog", "Wpisz katalog firmy."),
        ("ksiega", "Wybierz księgę."),
    ],
)
def test_pusty_wybor_to_odmowa_przy_polu_i_nic_nie_powstaje(
    tmp_path: Path,
    klient: TestClient,
    gotowe: None,
    otwarte: list[str],
    pole: str,
    komunikat: str,
) -> None:
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={**_dane(katalog), pole: ""})
    assert odpowiedz.status_code == 422
    assert komunikat in odpowiedz.text
    assert not katalog.exists()
    assert otwarte == []


def test_pusta_forma_wskazuje_pole_forma(tmp_path: Path, ust: UstawieniaStrony) -> None:
    formularz = FormData(list(_dane(tmp_path / "firma", forma="").items()))
    with pytest.raises(Odmowa) as blad:
        start._polecenie_nowej(formularz)
    assert blad.value.pole == "forma"
    assert blad.value.kod == "strona.pole_wymagane"


def test_zla_data_daje_odmowe_przy_polu(tmp_path: Path, klient: TestClient, gotowe: None) -> None:
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog, data_rozpoczecia="2027-13-01"))
    assert odpowiedz.status_code == 422
    assert "Dzień rozpoczęcia nie jest poprawną datą." in odpowiedz.text
    assert not katalog.exists()


def test_katalog_wzgledny_daje_odmowe_i_nic_nie_powstaje(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, klient: TestClient, gotowe: None
) -> None:
    monkeypatch.chdir(tmp_path)
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(Path("firma")))
    assert odpowiedz.status_code == 422
    assert "musi być ścieżką bezwzględną" in odpowiedz.text
    assert not (tmp_path / "firma").exists()


def test_niepusty_katalog_odmawia_i_nic_nie_powstaje(
    tmp_path: Path, klient: TestClient, gotowe: None, otwarte: list[str], ust: UstawieniaStrony
) -> None:
    katalog = tmp_path / "firma"
    katalog.mkdir()
    (katalog / "cudzy.txt").write_text("nie ruszać", encoding="utf-8")
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog))
    assert odpowiedz.status_code == 422
    assert "nie jest pusty" in odpowiedz.text
    assert [plik.name for plik in katalog.iterdir()] == ["cudzy.txt"]
    assert _wpisy(ust) == []
    assert otwarte == []


def test_nip_juz_w_rejestrze_odmawia_przed_zalozeniem(
    tmp_path: Path, ust: UstawieniaStrony, klient: TestClient, gotowe: None, otwarte: list[str]
) -> None:
    dopisz_firme(
        ust.rejestr,
        WpisFirmy(id=NIP, nazwa="Stara firma", config=(tmp_path / "stara" / "config.toml").resolve()),
    )
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog))
    assert odpowiedz.status_code == 422
    assert "jest już w rejestrze" in odpowiedz.text
    # Firma nie powstaje, więc rejestr nie dostaje drugiego wpisu z tym samym NIP-em
    assert not katalog.exists()
    assert _wpisy(ust) == [NIP]
    assert otwarte == []


# Każda dopuszczalna forma firmy: forma, opodatkowanie, status VAT i księga, jaką zakłada usługa
DOPUSZCZALNE_FORMY = [
    ("JDG", "SKALA", "CZYNNY", Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)),
    ("JDG", "SKALA", "ZWOLNIONY", Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)),
    ("JDG", "LINIOWY", "CZYNNY", Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)),
    ("JDG", "LINIOWY", "ZWOLNIONY", Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.ZWOLNIONY)),
    (
        "JDG",
        "RYCZALT",
        "CZYNNY",
        Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY),
    ),
    (
        "JDG",
        "RYCZALT",
        "ZWOLNIONY",
        Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY),
    ),
    (
        "SPOLKA_ZOO",
        "CIT_ESTONSKI",
        "CZYNNY",
        Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY),
    ),
    (
        "SPOLKA_ZOO",
        "CIT_ESTONSKI",
        "ZWOLNIONY",
        Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.ZWOLNIONY),
    ),
]


@pytest.mark.parametrize(("forma", "opodatkowanie", "vat", "oczekiwane"), DOPUSZCZALNE_FORMY)
def test_dopuszczalna_forma_zaklada_firme_i_otwiera_pulpit(
    tmp_path: Path,
    ust: UstawieniaStrony,
    klient: TestClient,
    gotowe: None,
    otwarte: list[str],
    forma: str,
    opodatkowanie: str,
    vat: str,
    oczekiwane: Cechy,
) -> None:
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie",
        data=_dane(katalog, forma=forma, opodatkowanie=opodatkowanie, vat=vat),
        follow_redirects=False,
    )
    # Pulpit otwiera się od razu: sesja wiąże się z nową firmą, bez ponownego startu
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/"
    assert otwarte == [NIP]
    assert _wpisy(ust) == [NIP]
    assert firmy(ust)[0].config == (katalog / "config.toml").resolve()

    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    try:
        firma = wczytaj_firme(conn)
    finally:
        conn.close()
    assert firma.na_dzien(DZIEN) == oczekiwane


# Układy, których usługa nie zakłada: odmowa przed utworzeniem czegokolwiek, także przy gotowych modułach
NIEDOPUSZCZALNE_FORMY = [
    ("JDG", "CIT", "CZYNNY"),
    ("JDG", "CIT_ESTONSKI", "ZWOLNIONY"),
    ("SPOLKA_ZOO", "SKALA", "ZWOLNIONY"),
    ("JDG", "KARTA", "CZYNNY"),
]


@pytest.mark.parametrize(("forma", "opodatkowanie", "vat"), NIEDOPUSZCZALNE_FORMY)
def test_niedopuszczalna_forma_odmawia_i_nic_nie_powstaje(
    tmp_path: Path,
    ust: UstawieniaStrony,
    klient: TestClient,
    gotowe: None,
    otwarte: list[str],
    forma: str,
    opodatkowanie: str,
    vat: str,
) -> None:
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data=_dane(katalog, forma=forma, opodatkowanie=opodatkowanie, vat=vat)
    )
    assert odpowiedz.status_code == 422
    assert not katalog.exists()
    assert _wpisy(ust) == []
    assert otwarte == []


def test_spolka_cywilna_bez_ksiegi_odmawia_przy_polu_ksiega(
    tmp_path: Path, ust: UstawieniaStrony, klient: TestClient, gotowe: None, otwarte: list[str]
) -> None:
    # Spółka cywilna ma kilka ksiąg, więc bez wyboru odmowa nazywa pole Księga, a nic nie powstaje
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie",
        data=_dane(katalog, forma="SPOLKA_CYWILNA", opodatkowanie="U_WSPOLNIKOW", vat="CZYNNY", ksiega=""),
    )
    assert odpowiedz.status_code == 422
    assert "Wybierz księgę." in odpowiedz.text
    assert not katalog.exists()
    assert _wpisy(ust) == []
    assert otwarte == []


def test_brak_ksiegi_spolki_cywilnej_to_odmowa_pola_ksiega(tmp_path: Path) -> None:
    formularz = FormData(
        list(
            _dane(
                tmp_path / "firma", forma="SPOLKA_CYWILNA", opodatkowanie="U_WSPOLNIKOW", vat="CZYNNY", ksiega=""
            ).items()
        )
    )
    with pytest.raises(Odmowa) as blad:
        start._polecenie_nowej(formularz)
    assert blad.value.kod == "strona.pole_wymagane"
    assert blad.value.pole == "ksiega"


def test_karta_podatkowa_odmawia_z_komunikatem_uslugi(
    tmp_path: Path, klient: TestClient, gotowe: None
) -> None:
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog, opodatkowanie="KARTA"))
    assert odpowiedz.status_code == 422
    assert "Program nie prowadzi karty podatkowej." in odpowiedz.text
    assert not katalog.exists()


def test_zalozenie_z_htmx_przekierowuje_przez_hx_redirect(
    tmp_path: Path,
    ust: UstawieniaStrony,
    klient: TestClient,
    gotowe: None,
    otwarte: list[str],
) -> None:
    # htmx zostawia w adresie nagłówek ekranu, więc po założeniu przejście na pulpit idzie nagłówkiem HX-Redirect
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie",
        data=_dane(katalog),
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert odpowiedz.status_code == 204
    assert odpowiedz.headers["HX-Redirect"] == "/"
    assert _wpisy(ust) == [NIP]


def test_brak_modulow_wymienia_braki_i_nie_zaklada_firmy(
    tmp_path: Path,
    ust: UstawieniaStrony,
    klient: TestClient,
    otwarte: list[str],
) -> None:
    # Bez gotowych modułów nowy program nie zakłada firmy, a ekran pokazuje, czego brakuje
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog))
    assert odpowiedz.status_code == 200
    assert "Nowy program nie prowadzi jeszcze modułów tej firmy: " in odpowiedz.text
    assert "rdzen" in odpowiedz.text
    assert 'value="stara"' in odpowiedz.text
    assert "Załóż w dotychczasowym programie" in odpowiedz.text
    assert not katalog.exists()
    assert _wpisy(ust) == []
    assert otwarte == []


def test_przycisk_dotychczasowego_programu_daje_kod_22(
    klient: TestClient, zakonczenia: list[int]
) -> None:
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={"droga": "stara"})
    assert odpowiedz.status_code == 200
    assert zakonczenia == [22]


@pytest.mark.parametrize("katalog_istnieje", [False, True])
def test_przerwane_zakladanie_nie_zostawia_firmy_i_daje_sie_ponowic(
    tmp_path: Path,
    ust: UstawieniaStrony,
    klient: TestClient,
    gotowe: None,
    otwarte: list[str],
    monkeypatch: pytest.MonkeyPatch,
    katalog_istnieje: bool,
) -> None:
    katalog = tmp_path / "firma"
    if katalog_istnieje:
        katalog.mkdir()
    wlasciwe_migruj = usluga.migruj

    def przerwij(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("przerwane w połowie migracji")

    # Przerwanie w połowie zakładania: po nim nie ma configu, bazy ani wpisu w rejestrze
    monkeypatch.setattr(usluga, "migruj", przerwij)
    # Wyjątek programu nie wychodzi z klienta: strona zamienia go na „Błąd programu”
    odpowiedz_bledu = klient.post("/pierwsze-uruchomienie", data=_dane(katalog))
    assert odpowiedz_bledu.status_code == 500
    assert "Błąd programu." in odpowiedz_bledu.text
    if katalog_istnieje:
        assert katalog.is_dir()
        assert list(katalog.iterdir()) == []
    else:
        assert not katalog.exists()
    assert _wpisy(ust) == []
    assert otwarte == []

    # Ponowna próba w tym samym katalogu się udaje
    monkeypatch.setattr(usluga, "migruj", wlasciwe_migruj)
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_dane(katalog), follow_redirects=False)
    assert odpowiedz.status_code == 303
    assert _wpisy(ust) == [NIP]
    assert otwarte == [NIP]
