"""Testy ładowania config.toml (core.config)."""

from __future__ import annotations

import tomllib

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config
from eliczydlo.klienci import wykonawca_zdalny
from tests.conftest import REPO_ROOT


def test_wczytaj_bez_prawa_odczytu_odmawia_z_nazwa_pliku(tmp_path, monkeypatch):
    """Brak prawa odczytu do configu to odmowa KonfiguracjaError z nazwą pliku i kodem `konfiguracja.nieczytelny`,
    a nie surowy `PermissionError` z `open`. Odczyt jest podmieniony, bo CI bywa rootem i wtedy chmod nie odmawia."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n', encoding="utf-8")

    oryginalny_open = type(plik).open

    def otworz_bez_prawa(self, *args, **kwargs):
        if self == plik:
            raise PermissionError(13, "Brak prawa odczytu")
        return oryginalny_open(self, *args, **kwargs)

    monkeypatch.setattr(type(plik), "open", otworz_bez_prawa)

    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)

    assert blad.value.kod == "konfiguracja.nieczytelny"
    assert str(plik) in str(blad.value)
    assert isinstance(blad.value.__cause__, PermissionError)


def test_znajdz_katalog_glowny_znajduje_repo_root():
    root = config.znajdz_katalog_glowny(REPO_ROOT / "src" / "eliczydlo" / "core")
    assert root == REPO_ROOT


def test_wczytaj_zly_toml_odmawia_komunikatem_o_pliku(tmp_path):
    """Błąd składni w config.toml to odmowa KonfiguracjaError, którą ekran awaryjny pokazuje
    z instrukcją. Surowy tomllib.TOMLDecodeError zabijał start jako „Nieoczekiwany błąd”.
    Plik w cp1250 (np. zapisany przez Notatnik) to ta sama odmowa, bo nie jest UTF-8."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnazwa = "Firma bez zamknięcia\n', encoding="utf-8")
    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)
    assert blad.value.kod == "konfiguracja.zly_toml"
    assert str(plik) in str(blad.value)

    plik.write_bytes(b'[firma]\nnazwa = "\xb3\xf3d\xba"\n')
    with pytest.raises(KonfiguracjaError) as kodowanie:
        config.wczytaj(sciezka_config=plik)
    assert kodowanie.value.kod == "konfiguracja.zly_toml"


def test_wczytaj_config():
    cfg = config.wczytaj(REPO_ROOT)
    assert cfg.firma_nip == "1122003017"
    assert cfg.sciezka("baza_danych") == REPO_ROOT / "dane" / "eliczydlo.db"
    assert cfg.ksef_srodowisko_domyslne == "test"
    assert cfg.ksef_base_url("test") == "https://api-test.ksef.mf.gov.pl/api/v2"


def test_przykladowy_config_zostawia_dane_podatnika_i_urzedu_puste():
    # Przykładowy config nie nosi danych podatnika ani urzędu: każde takie pole odmawia, dopóki puste.
    cfg = config.wczytaj(REPO_ROOT)
    with pytest.raises(KonfiguracjaError, match="data_urodzenia"):
        cfg.podatnik_data_urodzenia
    with pytest.raises(KonfiguracjaError, match="email"):
        cfg.podatnik_email
    with pytest.raises(KonfiguracjaError, match="adres_zamieszkania"):
        cfg.podatnik_adres_zamieszkania
    with pytest.raises(KonfiguracjaError, match="adres"):
        cfg.firma_adres
    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2024"):
        cfg.kwota_przychodu_2024
    with pytest.raises(KonfiguracjaError, match="kod_urzedu_skarbowego"):
        cfg.kod_urzedu_skarbowego
    # Status VAT z przykładu to „niezarejestrowany”, bo przykład nie ma rejestracji VAT-R.
    assert cfg.status_vat == "niezarejestrowany"


def test_config_bez_sekcji_dzialalnosc_odmawia_komunikatem_a_nie_keyerror(tmp_path):
    # Config bez [dzialalnosc] to brak daty startu: odmowa z kodem i instrukcją, nie surowy KeyError.
    cfg = config.Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    with pytest.raises(KonfiguracjaError) as blad:
        cfg.data_rozpoczecia
    assert blad.value.kod == "konfiguracja.data_rozpoczecia"
    assert cfg.data_zakonczenia is None


def test_wczytaj_bez_sekcji_sciezki_odmawia_nazwa_sekcji(tmp_path):
    """Poprawny TOML bez [sciezki] to odmowa KonfiguracjaError, a nie KeyError w połowie startu.
    Odmowa niesie nazwę sekcji i ścieżkę pliku, żeby ekran mówił, co poprawić."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnazwa = "Testowa"\nnip = "1122003017"\n', encoding="utf-8")

    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)

    assert blad.value.kod == "konfiguracja.brak_sciezek"
    assert "[sciezki]" in str(blad.value)
    assert str(plik) in str(blad.value)


def test_wczytaj_bez_nip_odmawia_nazwa_klucza(tmp_path):
    """Poprawny TOML bez `[firma] nip` to odmowa z nazwą klucza, nie KeyError."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnazwa = "Testowa"\n[sciezki]\nbaza_danych = "dane/k.db"\n', encoding="utf-8")

    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)

    assert blad.value.kod == "konfiguracja.brak_nip"
    assert "[firma] nip" in str(blad.value)
    assert str(plik) in str(blad.value)


def test_wczytaj_z_sciezkami_i_nipem_przechodzi(tmp_path):
    """Kontrola dodatnia: minimalny config z obiema sekcjami wczytuje się i zachowuje NIP."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n', encoding="utf-8")

    cfg = config.wczytaj(sciezka_config=plik)

    assert cfg.firma_nip == "1122003017"
    assert cfg.plik_config == plik


@pytest.mark.parametrize(
    ("tresc", "kod", "fragment"),
    [
        ('[firma]\nnip = "1122003017"\n[sciezki]\neksport = "dane/eksport"\n', "konfiguracja.brak_baza_danych", "baza_danych"),
        ('[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = ""\n', "konfiguracja.brak_baza_danych", "baza_danych"),
        ('[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = 5\n', "konfiguracja.brak_baza_danych", "baza_danych"),
        ('[firma]\nnip = 1122003017\n[sciezki]\nbaza_danych = "dane/k.db"\n', "konfiguracja.zly_nip", "w cudzysłowie"),
        ('[firma]\nnip = ""\n[sciezki]\nbaza_danych = "dane/k.db"\n', "konfiguracja.brak_nip", "w cudzysłowie"),
    ],
)
def test_wczytaj_zle_klucze_odmawiaja_nazwa_klucza_i_plikiem(tmp_path, tresc, kod, fragment):
    """Brak albo zły typ `[sciezki] baza_danych` i `[firma] nip` to odmowa KonfiguracjaError z kodem,
    nazwą klucza i plikiem, a nie `KeyError` ani pusta ścieżka do bazy. NIP wpisuje się w cudzysłowie."""
    plik = tmp_path / "config.toml"
    plik.write_text(tresc, encoding="utf-8")

    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)

    assert blad.value.kod == kod
    assert fragment in str(blad.value)
    assert str(plik) in str(blad.value)


@pytest.mark.parametrize(
    "dane",
    [{}, {"ksef": {}}, {"ksef": {"srodowisko_domyslne": ""}}, {"ksef": {"srodowisko_domyslne": "  "}}, {"ksef": "test"}],
    ids=["bez-sekcji", "bez-klucza", "pusty-napis", "same-spacje", "sekcja-nie-tabela"],
)
def test_ksef_srodowisko_domyslne_brak_to_odmowa_z_nazwa_klucza(tmp_path, dane):
    """Brak `[ksef] srodowisko_domyslne` w każdej postaci to odmowa KonfiguracjaError z kodem i nazwą klucza,
    a nie `KeyError` z głębi słownika."""
    cfg = config.Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)

    with pytest.raises(KonfiguracjaError) as blad:
        cfg.ksef_srodowisko_domyslne

    assert blad.value.kod == "konfiguracja.ksef_srodowisko_domyslne"
    assert "[ksef] srodowisko_domyslne" in str(blad.value)


def test_ksef_srodowisko_domyslne_nie_jest_zawezone_do_test_i_prod(tmp_path):
    """Zbiór środowisk należy do `[ksef.srodowiska]`, nie do własności: nazwa z configu wraca bez zmian."""
    cfg = config.Konfiguracja(katalog_glowny=tmp_path, dane_surowe={"ksef": {"srodowisko_domyslne": "prod"}})

    assert cfg.ksef_srodowisko_domyslne == "prod"


@pytest.mark.parametrize("wartosc", ["5260001546", [5260001546], ["123"], ["5260001546", "123"]])
def test_nip_pracodawcow_zly_format_odmawia_zamiast_listy_cyfr(tmp_path, wartosc):
    """Napis zamiast listy rozpadałby się na pojedyncze cyfry, liczba w liście wywalała się dopiero w stop art. 9a,
    a NIP z innym niż 10 liczbą cyfr to literówka. Każdy taki wpis to odmowa z kodem i przykładem."""
    cfg = config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"forma_prawna": "jdg"}, "podatki": {"nip_pracodawcow": wartosc}},
    )

    with pytest.raises(KonfiguracjaError) as blad:
        cfg.nip_pracodawcow

    assert blad.value.kod == "konfiguracja.nip_pracodawcow_format"
    assert '["1234563218"]' in str(blad.value)


def test_nip_pracodawcow_pokazuje_pierwszy_wpis_z_zla_liczba_cyfr(tmp_path):
    cfg = config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"forma_prawna": "jdg"}, "podatki": {"nip_pracodawcow": ["1122003017", "526000154"]}},
    )

    with pytest.raises(KonfiguracjaError) as blad:
        cfg.nip_pracodawcow

    assert "10 cyfr" in str(blad.value)
    assert "'526000154'" in str(blad.value)
    assert "'1122003017'" not in str(blad.value)


def test_nip_pracodawcow_z_myslnikami_przechodzi_i_zostaje_napisem(tmp_path):
    cfg = config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"forma_prawna": "jdg"}, "podatki": {"nip_pracodawcow": ["526-000-15-46"]}},
    )

    assert cfg.nip_pracodawcow == ["526-000-15-46"]


def test_nip_pracodawcow_spolki_zoo_zawsze_pusta_lista_bez_odmowy(tmp_path):
    # Spółka z o.o. nie ma pracodawcy w rozumieniu art. 9a: zły wpis w configu nie wywołuje odmowy.
    cfg = config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"forma_prawna": "sp_zoo"}, "podatki": {"nip_pracodawcow": "5260001546"}},
    )

    assert cfg.nip_pracodawcow == []


def test_config_z_bom_wczytuje_sie_jak_bez_bom(tmp_path):
    """Plik zapisany z BOM (Notatnik, PowerShell) wczytuje się tak samo jak bez BOM.

    Na starym kodzie `tomllib.load` odrzuca BOM, więc `wczytaj` rzuca `konfiguracja.zly_toml`."""
    tresc = '[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n'
    plik = tmp_path / "config.toml"
    plik.write_bytes(b"\xef\xbb\xbf" + tresc.encode("utf-8"))

    cfg = config.wczytaj(sciezka_config=plik)

    assert cfg.firma_nip == "1122003017"
    assert cfg.dane_surowe == tomllib.loads(tresc)


def test_config_z_bom_wysylany_na_laptop_bez_bom(tmp_path):
    """Config idzie na laptop bez U+FEFF, więc daje się wczytać przez `tomllib.loads` (ścieżka serwer → laptop).

    Na starym kodzie `_config_do_wyslania` zwraca tekst z U+FEFF na początku."""
    tresc = '[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n'
    plik = tmp_path / "config.toml"
    plik.write_bytes(b"\xef\xbb\xbf" + tresc.encode("utf-8"))
    cfg = config.wczytaj(sciezka_config=plik)

    wyslany = wykonawca_zdalny._config_do_wyslania(cfg)

    assert "\ufeff" not in wyslany
    assert tomllib.loads(wyslany) == cfg.dane_surowe
