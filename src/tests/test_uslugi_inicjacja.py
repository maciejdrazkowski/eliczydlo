"""Procedura startu nowego podmiotu.

brzmi: podpięcie zarejestrowanej spółki
ma być CZYNNOŚCIĄ KONFIGURACYJNĄ, nie projektem. Testy niżej mierzą
dokładnie to zdanie rozłożone na części: jedno polecenie ma zostawić
katalog, `config.toml`, zmigrowaną bazę z zapisanym właścicielem, ślad w
jej dzienniku zdarzeń i wpis w rejestrze — a wszystko, czego program za
człowieka nie zrobi (certyfikat KSeF na NIP, VAT-R, spis z natury), ma
być WYPISANE, nie przemilczane.

Druga połowa pliku to odmowy. Procedura, która da się wykonać w złym
miejscu, jest gorsza od jej braku: właściciel dostałby drugi podmiot
podpięty pod cudzy `config.toml` i dowiedziałby się o tym przy pierwszym
uruchomieniu bez `--config`."""

from __future__ import annotations

import re
import shlex
import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, InicjacjaError, KonfiguracjaError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db, podmiot as core_podmiot, sekrety
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import harmonogram, inicjacja, podmiot as uslugi_podmiot
from eliczydlo.uslugi import rejestr_podmiotow, wejscie

NIP_NOWY = "1132988888"
NIP_OBCY = "1122003017"
NIP_CYWILNEJ = "2110000002"
DATA_STARTU = date(2026, 9, 1)


def _koperta(nip: str = NIP_NOWY) -> Kontekst:
    return Kontekst.nowy(entity_id=nip, source="test", reason="podmiot zaloz")


@pytest.fixture
def rejestr(tmp_path: Path) -> Path:
    return tmp_path / "rejestr" / "podmioty.toml"


def _zaloz(tmp_path: Path, rejestr: Path, **nadpisania: object) -> inicjacja.WynikZalozenia:
    """Domyślnie JDG — bo tak wygląda podmiot, który program prowadzi dziś.

    Domyślnik żyje TUTAJ, w pomocniku testowym, a nie w
    `zaloz_podmiot`: procedura startu odmawia bez `forma_prawna`
    a testom, które mierzą coś innego niż forma, wolno tę
    odpowiedź podać raz w jednym miejscu. Testy formy prawnej podają ją
    jawnie — i to jest cała różnica między wygodą testu a domyślnikiem w
    kodzie."""
    parametry: dict[str, object] = {
        "kontekst": _koperta(),
        "nip": NIP_NOWY,
        "nazwa": "Nowa Firma Jan Kowalski",
        "data_rozpoczecia": DATA_STARTU,
        "rejestr": rejestr,
        "forma_prawna": "jdg",
    }
    parametry.update(nadpisania)
    katalog = parametry.pop("katalog", tmp_path / "podmioty" / "nowa")
    return inicjacja.zaloz_podmiot(Path(str(katalog)), **parametry)  # type: ignore[arg-type]


def _klucz_kwoty() -> str:
    """Klucz kwoty przychodu dla roku składania bieżącego: rok minus 2, jak w bramce JPK."""
    return f"kwota_przychodu_{inicjacja._rok_skladania_biezacy() - 2}"


# --------------------------------------------------------------------------
# Co powstaje
# --------------------------------------------------------------------------


def test_zalozenie_zostawia_katalog_config_i_zmigrowana_baze(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak w jednym zdaniu: baza powstawała PRZEZ SKUTEK UBOCZNY
    (`sqlite3.connect` tworzy plik przy otwarciu), a katalogu i configu
    nie robił nikt. Po tej paczce robi je jedno polecenie."""
    wynik = _zaloz(tmp_path, rejestr)

    assert wynik.plik_config.is_file()
    assert wynik.sciezka_bazy.is_file()
    assert wynik.migracje, "świeża baza ma przejść WSZYSTKIE migracje, nie zero"

    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.firma_nip == NIP_NOWY
    assert cfg.sciezka("baza_danych") == wynik.sciezka_bazy


def test_nowa_baza_ma_zapisanego_wlasciciela_od_pierwszego_otwarcia(
    tmp_path: Path, rejestr: Path
) -> None:
    """`wymagaj_zgodny` porównuje kopertę z wierszem `podmiot`. Baza bez
    tego wiersza przepuszcza pierwszy zapis kogokolwiek — a pierwszy
    zapis jest tym, który przesądza o właścicielu."""
    wynik = _zaloz(tmp_path, rejestr)

    conn = db.polacz(wynik.sciezka_bazy)
    try:
        wlasciciel = core_podmiot.wczytaj(conn)
    finally:
        conn.close()

    assert wlasciciel is not None
    assert wlasciciel.entity_id == NIP_NOWY
    assert wlasciciel.nazwa == "Nowa Firma Jan Kowalski"


def test_nowa_baza_odmawia_otwarcia_w_kontekscie_cudzego_configu(
    tmp_path: Path, rejestr: Path
) -> None:
    """`wymagaj_zgodny` obejmuje bazę nowego
    podmiotu OD PIERWSZEGO OTWARCIA, a nie dopiero od pierwszego
    księgowania. Pomyłka o config (skrót skopiowany między firmami) ma
    się skończyć odmową, zanim właściciel zobaczy nieswoją księgę."""
    wynik = _zaloz(tmp_path, rejestr)

    katalog_obcy = tmp_path / "podmioty" / "obcy"
    inicjacja.zaloz_podmiot(
        katalog_obcy,
        kontekst=_koperta(NIP_OBCY),
        nip=NIP_OBCY,
        nazwa="Obca Firma",
        data_rozpoczecia=DATA_STARTU,
        rejestr=rejestr,
        forma_prawna="jdg",
    )
    cfg_obcy = core_config.wczytaj(sciezka_config=katalog_obcy / "config.toml")

    conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(BazaError) as e:
            uslugi_podmiot.zapewnij_podmiot(cfg_obcy, conn)
    finally:
        conn.close()

    assert NIP_NOWY in str(e.value)
    assert NIP_OBCY in str(e.value)


def test_nowa_baza_odmawia_mutacji_z_cudza_koperta(
    tmp_path: Path, rejestr: Path
) -> None:
    """Druga brama, ta sama zasada (`uslugi.wejscie.operacja`): mutacja
    w imieniu cudzego podmiotu odbija się od bazy założonej procedurą tak
    samo jak od bazy właściciela."""
    wynik = _zaloz(tmp_path, rejestr)

    conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(BazaError):
            with wejscie.operacja(conn, _koperta(NIP_OBCY)):
                pass
    finally:
        conn.close()


def test_zalozenie_zostawia_slad_w_dzienniku_zdarzen_nowej_bazy(
    tmp_path: Path, rejestr: Path
) -> None:
    """Ślad idzie przez tę samą bramę co każda inna mutacja, więc niesie
    kopertę: `command_id`, `source`, `reason`. Założenie podmiotu bez
    śladu byłoby jedyną operacją programu, o której dziennik milczy."""
    kontekst = _koperta()
    _zaloz(tmp_path, rejestr, kontekst=kontekst)

    conn = db.polacz(tmp_path / "podmioty" / "nowa" / "dane" / "eliczydlo.db")
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT operacja, command_id, source, reason FROM dziennik_zdarzen"
        ).fetchall()
    finally:
        conn.close()

    slady = [w for w in wiersze if w["operacja"] == "podmiot.zalozony"]
    assert len(slady) == 1
    assert slady[0]["command_id"] == kontekst.command_id
    assert slady[0]["source"] == "test"


def test_wpis_w_rejestrze_wskazuje_config_nowego_podmiotu(
    tmp_path: Path, rejestr: Path
) -> None:
    wynik = _zaloz(tmp_path, rejestr)

    (wpis,) = rejestr_podmiotow.wczytaj(rejestr)

    assert wpis.entity_id == NIP_NOWY
    assert wpis.plik_config == wynik.plik_config.resolve()
    assert rejestr not in wynik.katalog.parents, (
        "rejestr ma leżeć POZA katalogiem podmiotu — inaczej znika razem z nim"
    )


# --------------------------------------------------------------------------
# Co zostaje właścicielowi
# --------------------------------------------------------------------------


def test_pola_ktorych_program_nie_zgaduje_sa_wypisane_jako_braki(
    tmp_path: Path, rejestr: Path
) -> None:
    """zasada programu: brak danych to odmowa z instrukcją, nie zero. Nowy
    `config.toml` ma te pola PUSTE świadomie, a procedura ma o nich
    powiedzieć od razu — nie przy pierwszym JPK, pół roku później."""
    wynik = _zaloz(tmp_path, rejestr)

    assert "[firma] adres" in wynik.braki_konfiguracji
    assert "[jpk] kod_urzedu_skarbowego" in wynik.braki_konfiguracji
    assert f"[jpk] {_klucz_kwoty()}" in wynik.braki_konfiguracji


def test_puste_imie_i_nazwisko_jdg_sa_brakami(tmp_path: Path, rejestr: Path) -> None:
    """Szablon JDG zostawia `imie` i `nazwisko` puste. Właściwość configu zwraca
    pusty napis bez wyjątku, więc lista braków ich nie widziała, a JPK_V7M
    wpisywał pusty `ImiePierwsze` do XML. Tu oba pola są puste, więc muszą być
    na liście.

    MUTACJA-DOWOD: bez `_niepusta_wlasnosc` w `_POLA_WYMAGANE_FORMY["jdg"]`
    obie pozycje znikają z listy i test jest czerwony."""
    wynik = _zaloz(tmp_path, rejestr)

    assert "[podatnik] imie" in wynik.braki_konfiguracji
    assert "[podatnik] nazwisko" in wynik.braki_konfiguracji


def test_uzupelnione_pole_znika_z_listy_brakow(tmp_path: Path, rejestr: Path) -> None:
    """Lista braków jest MIERZONA wywołaniem właściwości `core.config`,
    nie przepisana z szablonu — inaczej rozjechałaby się z prawdą po
    pierwszym uzupełnieniu pliku."""
    wynik = _zaloz(tmp_path, rejestr)
    tresc = wynik.plik_config.read_text(encoding="utf-8")
    wynik.plik_config.write_text(
        tresc.replace('adres = ""', 'adres = "ul. Testowa 1, Gdańsk"'), encoding="utf-8"
    )

    braki = inicjacja.braki_konfiguracji(
        core_config.wczytaj(sciezka_config=wynik.plik_config)
    )

    assert "[firma] adres" not in braki
    assert "[jpk] kod_urzedu_skarbowego" in braki


def test_czynnosci_wlasciciela_wymieniaja_to_czego_program_nie_zrobi(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Certyfikat KSeF wydaje się NA NIP, VAT-R składa się w urzędzie, a
    spis z natury robi człowiek w magazynie. Program ma je WYPISAĆ z
    gotowymi ścieżkami — wykonanie połowy z nich po cichu byłoby gorsze
    niż milczenie."""
    monkeypatch.setattr(inicjacja, "_platforma_biezaca", lambda: "win32")
    monkeypatch.setattr(inicjacja, "_dzisiaj", lambda: DATA_STARTU)
    wynik = _zaloz(tmp_path, rejestr)
    tekst = "\n".join(wynik.czynnosci_wlasciciela)

    assert "certyfikat KSeF" in tekst
    assert str(wynik.sekrety_katalog / "ksef-prod.p12") in tekst
    assert "VAT-R" in tekst
    assert "spis z natury" in tekst.lower()
    assert wynik.nazwa_zadania_harmonogramu in tekst
    assert DATA_STARTU.isoformat() in tekst, (
        "polecenie remanentu początkowego ma nieść datę rozpoczęcia, nie <datę>"
    )


def test_remanent_starej_firmy_nie_wpisuje_roku_startu(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Firma JDG od 1 marca 2015 r., lista układana 28 grudnia 2026 r. Ręcznie:
    2015 < 2026, więc w poleceniach remanentu nie ma `2015` ani `2015-03-01`,
    tylko miejsca `<rok>` i `<RRRR-MM-DD>`. Dwa polecenia: bez towarów kończy się
    `--wartosc 0 --spis-pusty.`, z towarami `--wartosc <kwota> --pozycja NAZWA:ILOSC:JM:CENA.`
    Stara postać `<kwota> --spis-pusty` znika."""
    monkeypatch.setattr(inicjacja, "_dzisiaj", lambda: date(2026, 12, 28))
    wynik = _zaloz(tmp_path, rejestr, data_rozpoczecia=date(2015, 3, 1))
    tekst = "\n".join(wynik.czynnosci_wlasciciela)
    remanenty = re.findall(r"kpir remanent ([^.\n]+)\.", tekst)

    assert len(remanenty) == 2
    for polecenie in remanenty:
        assert "2015" not in polecenie
    assert "kpir remanent --rok <rok> --data <RRRR-MM-DD> --wartosc 0 --spis-pusty." in tekst
    assert (
        "kpir remanent --rok <rok> --data <RRRR-MM-DD> --wartosc <kwota> "
        "--pozycja NAZWA:ILOSC:JM:CENA."
    ) in tekst
    assert "<kwota> --spis-pusty" not in tekst
    assert "`<rok>` to rok pierwszej księgi prowadzonej w programie" in tekst


def test_remanent_firmy_z_biezacego_roku_nosi_rok_i_date_startu(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start 1 września 2026 r., lista układana 28 grudnia 2026 r. Ręcznie: rok startu
    jest bieżący, więc polecenia nioszą `--rok 2026 --data 2026-09-01` i nie ma miejsc
    `<rok>` ani `<RRRR-MM-DD>`."""
    monkeypatch.setattr(inicjacja, "_dzisiaj", lambda: date(2026, 12, 28))
    wynik = _zaloz(tmp_path, rejestr)
    tekst = "\n".join(wynik.czynnosci_wlasciciela)

    assert "kpir remanent --rok 2026 --data 2026-09-01 --wartosc 0 --spis-pusty." in tekst
    assert (
        "kpir remanent --rok 2026 --data 2026-09-01 --wartosc <kwota> "
        "--pozycja NAZWA:ILOSC:JM:CENA."
    ) in tekst
    assert "<rok>" not in tekst


def test_remanent_starej_firmy_przechodzi_przez_parser(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Oba polecenia remanentu z miejscami `<rok>` i `<RRRR-MM-DD>` przechodzą przez
    parser, gdy wypełni się je rokiem i datą startu firmy (2015, 2015-03-01).
    Odmowa domeny (kod 1) jest dopuszczalna, odmowa składni (`SystemExit`) nie."""
    monkeypatch.setattr(inicjacja, "_dzisiaj", lambda: date(2026, 12, 28))
    wynik = _zaloz(tmp_path, rejestr, data_rozpoczecia=date(2015, 3, 1))
    remanenty = [
        argv for argv in _polecenia_z_listy(wynik.czynnosci_wlasciciela) if "remanent" in argv
    ]

    assert len(remanenty) == 2
    for argv in remanenty:
        try:
            main(argv)
        except SystemExit as e:
            pytest.fail(f"parser odrzucił polecenie z listy: {argv} (kod {e.code})")


#: Puste miejsca w poleceniach z listy i wartości, którymi test je wypełnia.
_PODSTAWIENIA = {
    "<kwota>": "0",
    "<rok>": "2015",
    "<RRRR-MM-DD>": "2015-03-01",
    "<id>": "1",
    "<nazwa>": "2026",
    "<koniec>": "2027-08-31",
    "<imię i nazwisko>": "Anna Testowa",
}


def test_czynnosci_na_serwerze_wypisuja_polecenia_systemd_creds(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lista na Linuksie kazała kłaść p12 w katalogu sekretów, szyfrować hasło DPAPI
    i wpisywać token do `secrets.toml`. Na źródle `systemd-credentials` program
    nie czyta ani pierwszego, ani drugiego (`sciezka_sekretu` daje poświadczenie,
    `wymagaj_zrodla_dpapi` odmawia), a token e-US nie ma czytnika w kodzie
    (`token_eus` występuje tylko w migracjach 0006, 0015, 0057).

    Liczone ręcznie: NIP 1132988888 daje nazwy poświadczeń `1132988888.ksef-prod.p12`,
    `1132988888.ksef-test.p12` i `1132988888.haslo_p12_prod`.

    MUTACJA-DOWOD: powrót do układu Windowsa dla zródła systemd wstawia
    `zaszyfruj-haslo-p12` do listy i test jest czerwony."""
    monkeypatch.setattr(inicjacja, "_platforma_biezaca", lambda: "linux")
    wynik = _zaloz(tmp_path, rejestr)
    tekst = "\n".join(wynik.czynnosci_wlasciciela)

    assert "systemd-creds encrypt --with-key=host --name=1132988888.ksef-prod.p12" in tekst
    assert "--name=1132988888.haslo_p12_prod" in tekst
    assert "LoadCredentialEncrypted=1132988888.ksef-prod.p12:" in tekst
    # Zdanie o tym, czego ta droga NIE używa, może nazwać polecenie DPAPI; zakazana
    # jest tylko czynność: wywołanie `sekrety zaszyfruj-haslo-p12` z plikiem config.
    assert re.search(r'eliczydlo --config "[^"]+" sekrety zaszyfruj-haslo-p12', tekst) is None
    assert str(wynik.sekrety_katalog / "ksef-prod.p12") not in tekst
    assert "secrets.toml" not in tekst
    assert "e-US" not in tekst


def _polecenia_z_listy(czynnosci: tuple[str, ...]) -> list[list[str]]:
    """Polecenia `eliczydlo --config "<plik>" ...` wycięte z listy czynności.

    Polecenie kończy się kropką zdania (tak pisze lista), więc wycięcie nie
    łapie ścieżek w nawiasach ani dat w środku zdania. Pusta miejsca `<...>`
    są wypełniane wartościami z `_PODSTAWIENIA`."""
    tekst = "\n".join(czynnosci)
    polecenia: list[list[str]] = []
    for plik, reszta in re.findall(r'eliczydlo --config "([^"]+)" ([^.\n]+)\.', tekst):
        for pusty, wartosc in _PODSTAWIENIA.items():
            reszta = reszta.replace(pusty, wartosc)
        assert "<" not in reszta, f"nie wypełniono miejsca w poleceniu: {reszta}"
        polecenia.append(["--config", plik, *shlex.split(reszta)])
    return polecenia


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_polecenia_z_listy_czynnosci_przechodza_przez_parser(
    tmp_path: Path, rejestr: Path, forma: str
) -> None:
    """Brak: lista podawała `kpir remanent --kwota` (parser zna `--wartosc`),
    `ksiegi konto` bez podpolecenia (kończy się pomocą i kodem 0), a
    część spółki nie miała okresu ani planu kont, bez których bilans nie ma gdzie
    trafić. Test wycina polecenia z listy i przepuszcza je przez prawdziwy
    parser. Odmowa parsera to `SystemExit`; odmowa domeny to kod 1 i jest
    dopuszczalna, bo nie dotyczy składni.

    MUTACJA-DOWOD: powrót do `--kwota` w liście albo do `ksiegi konto` bez
    podpolecenia czerwieni ten test."""
    wynik = _zaloz(tmp_path, rejestr, forma_prawna=forma)
    polecenia = _polecenia_z_listy(wynik.czynnosci_wlasciciela)

    assert polecenia, "lista czynności nie ma żadnego polecenia programu"
    for argv in polecenia:
        assert "konto" not in argv or argv[argv.index("konto") + 1] in ("lista", "zasiej"), (
            f"`ksiegi konto` bez podpolecenia: {argv}"
        )
        try:
            main(argv)
        except SystemExit as e:
            pytest.fail(f"parser odrzucił polecenie z listy: {argv} (kod {e.code})")


def test_polecenie_okresu_ma_nazwe_w_cudzyslowie(tmp_path: Path, rejestr: Path) -> None:
    """Nazwa okresu w poleceniu z listy idzie w cudzysłowie. Bez cudzysłowu nazwa z odstępem (np. `Rok 2026`)
    rozbija się w shlex na dwa słowa i `--nazwa` dostaje tylko `Rok`, a `2026` wpada jako osobny argument.
    Ręcznie: `<nazwa>` wypełnione `Rok 2026` ma dać jeden argument `--nazwa`.

    MUTACJA-DOWOD: powrót do `--nazwa <nazwa>` bez cudzysłowu czerwieni ten test."""
    wynik = _zaloz(tmp_path, rejestr, forma_prawna="sp_zoo")
    tekst = "\n".join(wynik.czynnosci_wlasciciela)
    polecenia = re.findall(r"ksiegi okres otworz ([^.\n]+)\.", tekst)

    assert len(polecenia) == 1
    argv = shlex.split(polecenia[0].replace("<nazwa>", "Rok 2026"))
    assert argv[argv.index("--nazwa") + 1] == "Rok 2026"


# --------------------------------------------------------------------------
# Odmowy — wszystkie PRZED pierwszym zapisem na dysk
# --------------------------------------------------------------------------


def test_niepusty_katalog_konczy_sie_odmowa_zamiast_ekranem_awaryjnym(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak. Odruchowa droga na skróty — skopiuj katalog firmy, zmień
    `config.toml`, skasuj bazę — trafia w zapadkę `BazaError`:
    `dane/eksport` przyszedł razem z kopią, więc brak pliku bazy wygląda
    dla programu jak UTRATA. Odmowa TUTAJ mówi o tym zawczasu."""
    katalog = tmp_path / "kopia-firmy"
    (katalog / "dane" / "eksport").mkdir(parents=True)
    (katalog / "dane" / "eksport" / "kpir-2026.csv").write_text("x", encoding="utf-8")

    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, katalog=katalog)

    assert "pusty" in str(e.value)
    assert not (katalog / "config.toml").exists(), (
        "odmowa ma paść PRZED pierwszym zapisem — inaczej zostaje katalog "
        "z configiem i bez bazy"
    )
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_katalog_pod_cudzym_configiem_konczy_sie_odmowa(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak: `znajdz_katalog_glowny` idzie w
    GÓRĘ, więc podmiot postawiony pod cudzym `config.toml` byłby otwierany
    bez `--config` jako TAMTEN podmiot.

    MUTACJA-DOWOD: celem jest `raise InicjacjaError` w
    `uslugi.inicjacja._zapewnij_brak_configu_nadrzednego` — zamiana go na
    `return` czerwieni ten test."""
    nadrzedny = tmp_path / "istniejace-repo"
    nadrzedny.mkdir()
    (nadrzedny / "config.toml").write_text('[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\n', encoding="utf-8")
    katalog = nadrzedny / "podmioty" / "nowa"

    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, katalog=katalog)

    assert str(nadrzedny / "config.toml") in str(e.value)
    assert not katalog.exists()


def test_nazwa_z_cudzyslowem_i_ukosnikiem_trafia_do_configu_bez_zmian(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak: nazwa szła do szablonu bez ucieczki TOML, więc cudzysłów i ukośnik psuły
    config.toml już po `mkdir`. Test sprawdza, że nazwa i katalog sekretów wracają
    z pliku takie same, jakie były podane.

    MUTACJA-DOWOD: bez `ucieczka_toml` w `zbuduj_config` `wczytaj` rzuca
    `TOMLDecodeError` i test jest czerwony."""
    nazwa = 'PPHU "Alfa" \\ sp. z o.o.'
    sekrety = 'sekrety "wspolne"'

    wynik = _zaloz(tmp_path, rejestr, nazwa=nazwa, sekrety_katalog=sekrety)

    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.dane_surowe["firma"]["nazwa"] == nazwa
    assert cfg.dane_surowe["sekrety"]["katalog"] == sekrety


def test_nazwa_ze_znakiem_nowej_linii_odmowa_przed_katalogiem(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak: znak nowej linii w nazwie dawał zepsuty config.toml po `mkdir`,
    a ponowienie kończyło się odmową „katalog nie jest pusty”.

    MUTACJA-DOWOD: bez sprawdzenia `tomllib.loads` przed `mkdir` katalog
    powstaje, a test jest czerwony."""
    katalog = tmp_path / "podmioty" / "nowa"

    with pytest.raises(InicjacjaError, match="config.toml"):
        _zaloz(tmp_path, rejestr, katalog=katalog, nazwa="Pierwsza\nDruga")

    assert not katalog.exists()
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_nip_bez_dziesieciu_cyfr_konczy_sie_odmowa(
    tmp_path: Path, rejestr: Path
) -> None:
    """NIP jest tu jednocześnie `entity_id`, segmentem katalogu sekretów,
    segmentem ścieżki kopii i częścią nazwy zadania Harmonogramu.
    Literówka rozjeżdża wszystkie cztery naraz."""
    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, nip="11329888")

    assert "dziesięciu cyfr" in str(e.value)
    assert not (tmp_path / "podmioty").exists()


def test_nip_z_separatorami_jest_przyjmowany(tmp_path: Path, rejestr: Path) -> None:
    """Kontrola do testu wyżej: `113-298-88-88` przepisany z KRS-u to ten
    sam NIP, nie błąd użytkownika."""
    wynik = _zaloz(
        tmp_path, rejestr, nip="113-298-88-88", kontekst=_koperta(NIP_NOWY)
    )

    assert wynik.entity_id == NIP_NOWY


def test_nip_z_bledna_cyfra_kontrolna_konczy_sie_odmowa_przed_katalogiem(
    tmp_path: Path, rejestr: Path
) -> None:
    """Jedna przekręcona cyfra daje numer, który wygląda jak NIP i nie
    istnieje. Dla 1132988884 suma ważona z wagami 6,5,7,2,3,4,5,6,7 to
    6+5+21+4+27+32+40+48+56 = 239; 239 mod 11 = 8, a ostatnia cyfra to 4.

    MUTACJA-DOWOD: bez sprawdzenia cyfry kontrolnej w `normalizuj_nip`
    katalog powstaje, a test jest czerwony."""
    katalog = tmp_path / "podmioty" / "nowa"

    with pytest.raises(InicjacjaError, match="cyfry kontrolnej"):
        _zaloz(tmp_path, rejestr, katalog=katalog, nip="1132988884")

    assert not katalog.exists()
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_nip_z_litera_konczy_sie_odmowa_zamiast_cichego_wyrzucenia(
    tmp_path: Path, rejestr: Path
) -> None:
    """Litera wyrzucana po cichu zamieniała `1132988888A` w NIP 1132988888,
    czyli zakładała podmiot pod numerem, którego nikt nie napisał.

    MUTACJA-DOWOD: stare `isdigit()` przepuszcza ten napis i katalog powstaje."""
    katalog = tmp_path / "podmioty" / "nowa"

    with pytest.raises(InicjacjaError, match="dziesięciu cyfr"):
        _zaloz(tmp_path, rejestr, katalog=katalog, nip="1132988888A")

    assert not katalog.exists()


@pytest.mark.parametrize("nip", ["PL 113-298-88-88", " 1132988888 "])
def test_nip_z_przedrostkiem_pl_i_spacjami_jest_przyjmowany(
    tmp_path: Path, rejestr: Path, nip: str
) -> None:
    wynik = _zaloz(tmp_path, rejestr, nip=nip)

    assert wynik.entity_id == NIP_NOWY


def test_koperta_w_imieniu_cudzego_podmiotu_konczy_sie_odmowa(
    tmp_path: Path, rejestr: Path
) -> None:
    """Odpowiednik `wymagaj_zgodny` dla chwili, w której bazy jeszcze nie
    ma i nie ma czego z czym porównać: koperta musi mówić w imieniu
    ZAKŁADANEGO podmiotu, inaczej ślad w dzienniku wskaże cudzą firmę."""
    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, kontekst=_koperta(NIP_OBCY))

    assert NIP_OBCY in str(e.value)
    assert NIP_NOWY in str(e.value)
    assert not (tmp_path / "podmioty").exists()


def test_podmiot_juz_w_rejestrze_konczy_sie_odmowa_przed_zapisem(
    tmp_path: Path, rejestr: Path
) -> None:
    """Jeden NIP to jedna baza. Odmowa musi paść PRZED `mkdir` — po
    założeniu drugiej bazy tego samego podmiotu wybór między nimi nie ma
    już poprawnej odpowiedzi."""
    _zaloz(tmp_path, rejestr)

    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, katalog=tmp_path / "podmioty" / "nowa-bis")

    assert NIP_NOWY in str(e.value)
    assert not (tmp_path / "podmioty" / "nowa-bis").exists()
    assert len(rejestr_podmiotow.wczytaj(rejestr)) == 1


def test_config_w_rejestrze_pod_innym_nip_konczy_sie_odmowa_przed_katalogiem(
    tmp_path: Path, rejestr: Path
) -> None:
    """Pomyłka w NIP-ie: właściciel zakładał podmiot pod NIP_NOWY, usunął katalog
    i zakłada od nowa pod NIP_OBCY w tym samym miejscu. Stary wpis wskazuje ten sam
    `config.toml`, a NIP jest inny, więc sprawdzenie samego NIP-u przepuszczało
    zapis configu i bazy, a dopiero `dopisz` odmawiał (`RejestrError`) i zostawia
    katalog. Odmowa musi być przed `mkdir`.

    MUTACJA-DOWOD: bez sprawdzenia `plik_config_nowy` w pętli rejestru katalog
    powstaje, a wyjątek nie jest `InicjacjaError`; test jest czerwony."""
    katalog = tmp_path / "podmioty" / "nowa"
    _zaloz(tmp_path, rejestr, katalog=katalog)
    shutil.rmtree(katalog)

    with pytest.raises(InicjacjaError, match="w tym samym miejscu") as e:
        _zaloz(
            tmp_path,
            rejestr,
            katalog=katalog,
            nip=NIP_OBCY,
            kontekst=_koperta(NIP_OBCY),
        )

    assert NIP_NOWY in str(e.value)
    assert not katalog.exists()
    assert [w.entity_id for w in rejestr_podmiotow.wczytaj(rejestr)] == [NIP_NOWY]


def test_pusta_nazwa_konczy_sie_odmowa(tmp_path: Path, rejestr: Path) -> None:
    """Nazwa trafia do tabeli `podmiot` i to ona pojawia się w
    komunikacie odmowy przy pomyłce o bazę — sam NIP nie mówi
    człowiekowi, którą firmę właśnie otworzył."""
    with pytest.raises(InicjacjaError):
        _zaloz(tmp_path, rejestr, nazwa="   ")


# --------------------------------------------------------------------------
# Droga właściciela: przez CLI, nie przez import
# --------------------------------------------------------------------------


def test_cli_zaklada_podmiot_i_wypisuje_czynnosci(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Ta sama droga, którą pójdzie właściciel po rejestracji spółki."""
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))
    katalog = tmp_path / "podmioty" / "spolka"

    kod = main(
        [
            "podmiot",
            "zaloz",
            "--katalog",
            str(katalog),
            "--nip",
            NIP_NOWY,
            "--nazwa",
            "Nowa Spółka sp. z o.o.",
            "--forma",
            "sp_zoo",
            "--data-rozpoczecia",
            DATA_STARTU.isoformat(),
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert (katalog / "config.toml").is_file()
    assert (katalog / "dane" / "eliczydlo.db").is_file()
    assert "CZYNNOŚCI" in wyjscie
    assert "VAT-R" in wyjscie
    assert f"EliczydloKsefPull-{NIP_NOWY}" in wyjscie
    assert len(rejestr_podmiotow.wczytaj(rejestr)) == 1


def test_cli_zla_data_rozpoczecia_konczy_sie_komunikatem_nie_tracebackiem(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))

    kod = main(
        [
            "podmiot",
            "zaloz",
            "--katalog",
            str(tmp_path / "podmioty" / "spolka"),
            "--nip",
            NIP_NOWY,
            "--nazwa",
            "Nowa Spółka",
            "--forma",
            "jdg",
            "--data-rozpoczecia",
            "01.09.2026",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("BŁĄD: ")
    assert "--data-rozpoczecia" in wyjscie
    assert not (tmp_path / "podmioty" / "spolka").exists()
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_cli_lista_pustego_rejestru_mowi_co_zrobic(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """zasada programu na spisie: pusta lista bez instrukcji nie różni się
    dla właściciela od zepsutego polecenia."""
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))

    kod = main(["podmiot", "lista"])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "pusty" in wyjscie
    assert "podmiot zaloz" in wyjscie
    assert "podmiot zarejestruj" in wyjscie


def test_cli_lista_wypisuje_oba_podmioty_i_wskazuje_biezacy(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))
    pierwszy = _zaloz(tmp_path, rejestr)
    inicjacja.zaloz_podmiot(
        tmp_path / "podmioty" / "druga",
        kontekst=_koperta(NIP_OBCY),
        nip=NIP_OBCY,
        nazwa="Druga Firma",
        data_rozpoczecia=DATA_STARTU,
        rejestr=rejestr,
        forma_prawna="jdg",
    )

    kod = main(["--config", str(pierwszy.plik_config), "podmiot", "lista"])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert NIP_NOWY in wyjscie
    assert NIP_OBCY in wyjscie
    linia_biezaca = [w for w in wyjscie.splitlines() if "wskazany --config" in w]
    assert len(linia_biezaca) == 1
    assert NIP_NOWY in linia_biezaca[0]


def test_cli_zarejestruj_dopisuje_podmiot_sprzed_rejestru(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Instalacja właściciela jest starsza niż rejestr. Spis, który
    pomija pierwszą firmę, jest gorszy niż brak spisu — wygląda na
    kompletny."""
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))
    katalog = tmp_path / "stara-firma"
    katalog.mkdir()
    (katalog / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnazwa = "Stara Firma"\nnip = "{NIP_OBCY}"\n\n[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n', encoding="utf-8"
    )

    kod = main(["--config", str(katalog / "config.toml"), "podmiot", "zarejestruj"])

    assert kod == 0
    assert "Stara Firma" in capsys.readouterr().out
    (wpis,) = rejestr_podmiotow.wczytaj(rejestr)
    assert wpis.entity_id == NIP_OBCY


def test_cli_zarejestruj_dwa_razy_konczy_sie_komunikatem(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))
    katalog = tmp_path / "stara-firma"
    katalog.mkdir()
    (katalog / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnazwa = "Stara Firma"\nnip = "{NIP_OBCY}"\n\n[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n', encoding="utf-8"
    )
    argv = ["--config", str(katalog / "config.toml"), "podmiot", "zarejestruj"]
    assert main(argv) == 0
    capsys.readouterr()

    assert main(argv) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")


# --------------------------------------------------------------------------
# — forma prawna: podmiot bez niej NIE POWSTAJE
#
# Wcześniej procedura startu znała jeden rodzaj podmiotu i nie wiedziała
# o tym: szablon `config.toml` był szablonem osoby fizycznej w czterech
# miejscach naraz ([podatnik], komentarz przy data_rozpoczecia, [podatki]
# nip_pracodawcow, [jpk] kwota_przychodu_<rok>), a spółka dostawała je
# wszystkie i żadnego z nich nie mogła wypełnić. Testy niżej mierzą, że
# gałąź spółki NIE JEST gałęzią JDG z innym napisem w nazwie.
# --------------------------------------------------------------------------


def test_zalozenie_bez_formy_konczy_sie_odmowa_z_instrukcja(
    tmp_path: Path, rejestr: Path
) -> None:
    """Sedno BEZ WARTOŚCI DOMYŚLNEJ.

    Domyślnik zamieniłby formę prawną w założenie, a formy prawnej —
    inaczej niż formy opodatkowania — nie da się zmienić deklaracją.
    Odmowa ma nieść INSTRUKCJĘ, nie sam komunikat: właściciel ma
    dowiedzieć się, co wpisać, a nie tylko że czegoś brakuje.

    MUTACJA-DOWOD: celem jest gałąź `if forma_prawna is None:
    raise` w `uslugi.inicjacja.zaloz_podmiot` — zastąpienie jej cichym
    `forma_prawna = "jdg"` (czyli dokładnie tym domyślnikiem, którego 
    zakazuje) czerwieni ten test i
    `test_cli_bez_formy_konczy_sie_komunikatem_nie_tracebackiem`, i tylko
    je: reszta pliku podaje formę jawnie."""
    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, forma_prawna=None)

    tresc = str(e.value)
    assert "--forma jdg" in tresc
    assert "--forma sp_zoo" in tresc
    assert not (tmp_path / "podmioty").exists(), (
        "odmowa ma paść PRZED mkdir — inaczej zostaje na dysku podmiot bez "
        "rozpoznawalnej księgi"
    )
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_nieznana_forma_konczy_sie_odmowa_przed_zapisem(
    tmp_path: Path, rejestr: Path
) -> None:
    """`"spzoo"` (bez podkreślnika) jest poprawnym napisem i niepoprawną
    formą. Gdyby odmowa padła dopiero przy budowaniu treści configu, na
    dysku zostałby katalog — czyli dokładnie ten stan pośredni, którego
    procedura startu ma nie produkować."""
    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, forma_prawna="spzoo")

    assert "'jdg'" in str(e.value) and "'sp_zoo'" in str(e.value)
    assert not (tmp_path / "podmioty").exists()


def test_spolka_dostaje_config_bez_zalozen_osoby_fizycznej(
    tmp_path: Path, rejestr: Path
) -> None:
    """Cztery miejsca z, zmierzone naraz.

    Nieobecność jest tu MOCNIEJSZYM twierdzeniem niż obecność: pusta
    sekcja `[podatnik]` w pliku spółki wyglądałaby na pole do
    uzupełnienia i właściciel próbowałby je uzupełnić."""
    import tomllib

    wynik = _zaloz(
        tmp_path,
        rejestr,
        nazwa="Nowa Spółka sp. z o.o.",
        forma_prawna="sp_zoo",
    )
    dane = tomllib.loads(wynik.plik_config.read_text(encoding="utf-8"))

    assert "podatnik" not in dane, "spółka nie ma imienia ani daty urodzenia"
    assert "nip_pracodawcow" not in dane.get("podatki", {}), (
        "art. 9a ust. 3 ustawy o PIT — dla spółki pojęcie bez desygnatu"
    )
    assert _klucz_kwoty() not in dane["jpk"], (
        "dane autoryzujące osoby fizycznej do bramki JPK_V7M"
    )
    tresc = wynik.plik_config.read_text(encoding="utf-8")
    assert "Wyznacza datę remanentu początkowego" not in tresc, (
        "komentarz JDG przy data_rozpoczecia — spółka nie ma pozycji 1 KPIR"
    )
    assert "NIE wyznacza remanentu początkowego" in tresc, (
        "różnica ma być NAZWANA w pliku, nie tylko nieobecna: właściciel "
        "czyta ten komentarz, szukając daty remanentu"
    )

    assert dane["spolka"]["krs"] == "", "KRS jest DO UZUPEŁNIENIA, nie zgadnięty"
    assert dane["spolka"]["kapital_zakladowy"] == ""
    assert dane["rok_obrotowy"]["poczatek"] == DATA_STARTU, (
        ": rok obrotowy jako para dat, początek znany przy zakładaniu"
    )
    assert dane["rok_obrotowy"]["koniec"] == "", (
        "koniec pierwszego roku obrotowego jest decyzją właściciela, nie "
        "wyliczeniem — pierwszy rok bywa dłuższy niż dwanaście miesięcy"
    )


def test_jdg_zostaje_przy_swoim_szablonie(tmp_path: Path, rejestr: Path) -> None:
    """Kontrola do testu wyżej. Rozgałęzienie, które przy okazji zabiera
    coś podmiotowi JDG, jest regresją, a nie rozszerzeniem."""
    import tomllib

    wynik = _zaloz(tmp_path, rejestr, forma_prawna="jdg")
    dane = tomllib.loads(wynik.plik_config.read_text(encoding="utf-8"))

    assert dane["podatnik"]["imie"] == ""
    assert dane["podatki"]["nip_pracodawcow"] == []
    assert dane["jpk"][_klucz_kwoty()] == ""
    assert "spolka" not in dane
    assert "rok_obrotowy" not in dane


def test_status_vat_nie_jest_zgadywany_tylko_wchodzi_na_liste_brakow(
    tmp_path: Path, rejestr: Path
) -> None:
    """Brak: szablon wpisywał `status_vat = "niezarejestrowany"` bez pytania, a od
    tego pola zależy, czy wysyłka JPK jest dozwolona. Pole zostaje puste, trafia
    na listę braków, a odczyt przed uzupełnieniem odmawia.

    MUTACJA-DOWOD: powrót do wartości domyślnej w szablonie czerwieni ten test."""
    wynik = _zaloz(tmp_path, rejestr)

    assert "[dzialalnosc] status_vat" in wynik.braki_konfiguracji
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.dane_surowe["dzialalnosc"]["status_vat"] == ""
    with pytest.raises(KonfiguracjaError, match="status_vat"):
        _ = cfg.status_vat


def test_klucz_kwoty_przychodu_idzie_za_rokiem_skladania(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Brak: szablon i lista braków znały na stałe `kwota_przychodu_2024`, a bramka
    JPK liczy klucz jako rok składania minus 2. Od 2027 r. lista kazała wpisać
    klucz, którego JPK nie czyta, a tego, który czyta, nie było na liście.

    Ręcznie: składanie w 2027 r. minus 2 to 2025, więc klucz to kwota_przychodu_2025.

    MUTACJA-DOWOD: stałe 2024 w szablonie albo w liście braków czerwieni ten test."""
    monkeypatch.setattr(inicjacja, "_rok_skladania_biezacy", lambda: 2027)

    wynik = _zaloz(tmp_path, rejestr)

    assert "[jpk] kwota_przychodu_2025" in wynik.braki_konfiguracji
    assert "[jpk] kwota_przychodu_2024" not in wynik.braki_konfiguracji
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.dane_surowe["jpk"]["kwota_przychodu_2025"] == ""
    assert "kwota_przychodu_2024" not in cfg.dane_surowe["jpk"]


def test_program_rozpoznaje_forme_ksiegi_zalozonego_podmiotu(
    tmp_path: Path, rejestr: Path
) -> None:
    """Pytanie, którego program do tej pory nie umiał zadać, bo znał
    jedną odpowiedź. Rozpoznanie ma działać na DWÓCH poziomach: w wyniku
    procedury (dla polecenia, które właśnie się wykonało) i w konfiguracji
    odczytanej z dysku (dla każdego następnego uruchomienia)."""
    spolka = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "spolka",
        nazwa="Nowa Spółka sp. z o.o.",
        forma_prawna="sp_zoo",
    )
    jdg = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "jednoosobowa",
        nip=NIP_OBCY,
        kontekst=_koperta(NIP_OBCY),
        forma_prawna="jdg",
    )

    assert spolka.forma_prawna == "sp_zoo"
    assert spolka.rodzaj_ksiegi == "ksiegi_handlowe"
    assert jdg.forma_prawna == "jdg"
    assert jdg.rodzaj_ksiegi == "kpir"

    cfg_spolki = core_config.wczytaj(sciezka_config=spolka.plik_config)
    cfg_jdg = core_config.wczytaj(sciezka_config=jdg.plik_config)
    assert cfg_spolki.rodzaj_ksiegi == "ksiegi_handlowe"
    assert cfg_jdg.rodzaj_ksiegi == "kpir"


def test_braki_spolki_nie_kaza_uzupelniac_pol_osoby_fizycznej(
    tmp_path: Path, rejestr: Path
) -> None:
    """Lista czynności, która każe zrobić rzecz niemożliwą, uczy ignorować
    całą listę. `[podatnik] data_urodzenia` w brakach spółki byłoby
    dokładnie taką pozycją."""
    wynik = _zaloz(
        tmp_path, rejestr, nazwa="Nowa Spółka sp. z o.o.", forma_prawna="sp_zoo"
    )

    assert "[spolka] krs" in wynik.braki_konfiguracji
    assert "[spolka] kapital_zakladowy" in wynik.braki_konfiguracji
    assert "[firma] adres" in wynik.braki_konfiguracji
    assert "[jpk] kod_urzedu_skarbowego" in wynik.braki_konfiguracji

    for pole_osoby_fizycznej in (
        "[podatnik] data_urodzenia",
        "[podatnik] email",
        f"[jpk] {_klucz_kwoty()}",
    ):
        assert pole_osoby_fizycznej not in wynik.braki_konfiguracji


def test_spolka_cywilna_dostaje_na_liste_brakow_email_spolki(
    tmp_path: Path, rejestr: Path
) -> None:
    """JPK_V7M spółki cywilnej idzie pod `Podmiot1/OsobaNiefizyczna`, a jej
    element `Email` jest obowiązkowy (`jpk/v7m.py`, gałąź inna niż jdg, czyta
    `cfg.spolka_email`). Szablon nie miał sekcji `[spolka]`, a lista braków
    była pusta, więc właściciel dowiadywał się o tym przy pierwszym JPK.

    Liczone ręcznie: świeża spółka cywilna ma `[spolka] email = ""`, więc
    braki zawierają `[spolka] email`, a nie zawierają `[spolka] krs` ani
    `[podatnik] email`.

    MUTACJA-DOWOD: bez wpisu `("[spolka] email", ...)` w
    `_POLA_WYMAGANE_FORMY["sp_cywilna"]` pozycja nie pojawia się na liście."""
    wynik = _zaloz(
        tmp_path, rejestr, nazwa="Spółka Cywilna Alfa", forma_prawna="sp_cywilna"
    )

    assert "[spolka] email" in wynik.braki_konfiguracji
    assert "[spolka] krs" not in wynik.braki_konfiguracji
    assert "[podatnik] email" not in wynik.braki_konfiguracji


def test_config_sprzed_decyzji_o_formie_dostaje_odmowe_zamiast_domyslnego_jdg(
    tmp_path: Path,
) -> None:
    """Instalacja właściciela jest starsza niż decyzja. Program NIE MA
    prawa wywnioskować „to JDG" z tego, że plik jest stary — podmiot
    właściciela faktycznie jest JDG, ale wnioskowanie o tym z wieku pliku
    jest tym samym błędem, który `migrations/0026` odrzucił przy formie
    opodatkowania."""
    katalog = tmp_path / "stara-firma"
    katalog.mkdir()
    (katalog / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnazwa = "Stara Firma"\nnip = "{NIP_OBCY}"\n\n[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n', encoding="utf-8"
    )
    cfg = core_config.wczytaj(sciezka_config=katalog / "config.toml")

    with pytest.raises(KonfiguracjaError) as e:
        _ = cfg.forma_prawna
    assert "jdg" in str(e.value) and "sp_zoo" in str(e.value)

    assert inicjacja.braki_konfiguracji(cfg) == ("[firma] forma_prawna",), (
        "dopóki nie wiadomo, DLA KOGO jest ten plik, wypisywanie kolejnych "
        "braków jest zgadywaniem gałęzi"
    )


def test_slad_w_dzienniku_niesie_forme_prawna(tmp_path: Path, rejestr: Path) -> None:
    """`config.toml` da się później podmienić, dziennika zdarzeń nie.
    Pytanie „jaką księgę ta baza miała prowadzić od pierwszej sekundy" ma
    mieć odpowiedź w BAZIE, nie tylko w pliku obok niej."""
    import json

    wynik = _zaloz(
        tmp_path, rejestr, nazwa="Nowa Spółka sp. z o.o.", forma_prawna="sp_zoo"
    )

    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    try:
        (wiersz,) = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'podmiot.zalozony'"
        ).fetchall()
    finally:
        conn.close()

    assert json.loads(wiersz["dane_po"])["forma_prawna"] == "sp_zoo"


def test_czynnosci_spolki_mowia_o_bilansie_otwarcia_nie_o_remanencie(
    tmp_path: Path, rejestr: Path
) -> None:
    """Lista czynności właściciela jest gałęziona formą prawną, bo
    czynności są inne. Polecenie `kpir remanent` podane spółce byłoby
    instrukcją wykonania czynności, której spółka nie wykonuje."""
    wynik = _zaloz(
        tmp_path, rejestr, nazwa="Nowa Spółka sp. z o.o.", forma_prawna="sp_zoo"
    )
    tekst = "\n".join(wynik.czynnosci_wlasciciela)

    assert "bilans otwarcia" in tekst.lower()
    assert "rok obrotowy" in tekst.lower()
    assert "kpir remanent" not in tekst
    assert "spis z natury" not in tekst.lower()
    # To, czego program NIE ZROBI za właściciela, jest wspólne obu formom —
    # certyfikat KSeF wydaje się na NIP niezależnie od formy prawnej.
    assert "certyfikat KSeF" in tekst
    assert "VAT-R" in tekst


def test_zdanie_o_granicy_przestalo_klamac_i_nie_zniknelo(
    tmp_path: Path, rejestr: Path
) -> None:
    """Zdanie „ksiąg handlowych ta wersja nie prowadzi" było uczciwe i
    przestało być prawdziwe. Miało zostać PRZEPISANE, nie skasowane po
    cichu — a nowa wersja ma nazwać granicę, która naprawdę istnieje.

    Trzecia wersja tego testu. Dwie poprzednie wymagały braków, które
    już nie istnieją: dekretacji, bilansu i CIT-8 jako rzeczy, których program
    nie ma. Test kodujący nieaktualny brak jest gorszy niż brak testu, bo
    zieleni się i pilnuje, żeby zdanie kłamało dalej. Granica nazywa to, co
    program umie (w tym odliczenie straty w CIT-8), i to, co zapisuje do złożenia
    w urzędzie bez wysyłania. Dla spółki cywilnej to KPiR spółki, nie osoby."""
    spolka = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "spolka",
        nazwa="Nowa Spółka sp. z o.o.",
        forma_prawna="sp_zoo",
    )
    granica_spolki = [
        c for c in spolka.czynnosci_wlasciciela if c.startswith("GRANICA:")
    ]

    assert len(granica_spolki) == 1, "granica ma być wypisana, nie przemilczana"
    assert "ksiąg handlowych ta wersja nie prowadzi" not in granica_spolki[0], (
        "to zdanie przestało być prawdziwe po — model ksiąg istnieje"
    )
    assert "Wn = Ma" in granica_spolki[0]
    for co_umie in (
        "dekretację faktur",
        "rachunek zysków i strat",
        "CIT-8",
        "odliczenie straty z lat ubiegłych",
    ):
        assert co_umie in granica_spolki[0], (
            "granica ma nazywać także to, co program UMIE — inaczej "
            "właściciel nie wie, czego szukać"
        )
    for polecenie in ("cit cit8 eksport", "ksiegi sprawozdanie xml", "jpk kr-pd generuj"):
        assert polecenie in granica_spolki[0], (
            "pliki, które program zapisuje do złożenia, nazywamy poleceniem"
        )
    assert "NIE MA" not in granica_spolki[0]
    assert "nie prowadzi" not in granica_spolki[0]

    jdg = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "jednoosobowa",
        nip=NIP_OBCY,
        kontekst=_koperta(NIP_OBCY),
        forma_prawna="jdg",
    )
    granica_jdg = [c for c in jdg.czynnosci_wlasciciela if c.startswith("GRANICA:")]
    assert len(granica_jdg) == 1
    assert granica_jdg[0] != granica_spolki[0]

    # Jeden NIP to jedna baza (procedura startu odmawia drugiego podmiotu pod tym
    # samym NIP-em), więc spółka cywilna dostaje własny numer.
    cywilna = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "cywilna",
        nip=NIP_CYWILNEJ,
        kontekst=_koperta(NIP_CYWILNEJ),
        nazwa="Spółka Cywilna Alfa",
        forma_prawna="sp_cywilna",
    )
    granica_cywilnej = [c for c in cywilna.czynnosci_wlasciciela if c.startswith("GRANICA:")]
    assert len(granica_cywilnej) == 1
    assert "program prowadzi KPiR spółki cywilnej" in granica_cywilnej[0]
    assert "program prowadzi KPiR osoby fizycznej" not in granica_cywilnej[0], (
        "spółka cywilna nie prowadzi KPiR osoby fizycznej; zdanie dla JDG jest tu kłamstwem"
    )
    assert granica_cywilnej[0] != granica_jdg[0]


def test_jpk_v7m_dla_spolki_odmawia_zdaniem_a_nie_sladem_stosu(
    tmp_path: Path, rejestr: Path
) -> None:
    """Granica, którą otwiera założenie spółki.

    `jpk/v7m.py` buduje `Podmiot1/OsobaFizyczna` na stałe i czyta
    `[podatnik]`. Dawniej config bez tej sekcji był nieosiągalny,
    więc `dane_surowe["podatnik"]["imie"]` nie miało jak paść. Od chwili,
    w której spółkę da się założyć — ma. Odmowa musi być ZDANIEM: gołe
    `KeyError: 'podatnik'` mówi właścicielowi, że program się zepsuł, a
    nie że złożenie tej deklaracji jeszcze nie jest zbudowane."""
    wynik = _zaloz(
        tmp_path, rejestr, nazwa="Nowa Spółka sp. z o.o.", forma_prawna="sp_zoo"
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)

    with pytest.raises(KonfiguracjaError) as e:
        _ = cfg.podatnik_imie

    tresc = str(e.value)
    assert "sp_zoo" in tresc
    assert "OsobaNiefizyczna" in tresc, (
        "komunikat ma nazwać element, którego brakuje w generatorze — inaczej "
        "jest tylko odmową bez adresu"
    )


def test_cli_bez_formy_konczy_sie_komunikatem_nie_tracebackiem(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Droga właściciela: `--forma` pominięte w poleceniu. Argparse
    umiałby tu tylko „the following arguments are required" — odmowa
    warstwy usług mówi, CO wpisać i dlaczego tego nie da się zmienić
    później."""
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))

    kod = main(
        [
            "podmiot",
            "zaloz",
            "--katalog",
            str(tmp_path / "podmioty" / "bezformy"),
            "--nip",
            NIP_NOWY,
            "--nazwa",
            "Podmiot Bez Formy",
            "--data-rozpoczecia",
            DATA_STARTU.isoformat(),
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("BŁĄD: ")
    assert "--forma jdg" in wyjscie
    assert not (tmp_path / "podmioty" / "bezformy").exists()
    assert rejestr_podmiotow.wczytaj(rejestr) == ()


def test_cli_mowi_jaka_ksiege_zalozony_podmiot_prowadzi(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Procedura, która milczy o tym, którą księgę właśnie założyła,
    zostawia właścicielowi sprawdzanie tego w pliku."""
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(rejestr))

    kod = main(
        [
            "podmiot",
            "zaloz",
            "--katalog",
            str(tmp_path / "podmioty" / "spolka"),
            "--nip",
            NIP_NOWY,
            "--nazwa",
            "Nowa Spółka sp. z o.o.",
            "--forma",
            "sp_zoo",
            "--data-rozpoczecia",
            DATA_STARTU.isoformat(),
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "sp_zoo" in wyjscie
    assert "pełne księgi rachunkowe" in wyjscie
    assert "kpir remanent" not in wyjscie, (
        "spółce nie wolno PODAĆ polecenia remanentu; nazwanie remanentu po "
        "to, żeby powiedzieć, że go nie ma, jest czymś innym"
    )


# --------------------------------------------------------------------------
# Ślad logu okna w katalogu nowego podmiotu
# --------------------------------------------------------------------------


def test_dane_logi_po_starcie_okna_bez_configu_nie_blokuja_zalozenia(
    tmp_path: Path, rejestr: Path
) -> None:
    """Okno startujące bez configu zostawia `dane/logi/gui.log` obok miejsca
    wskazanego zmienną `ELICZYDLO_CONFIG`; to nie jest kopia firmy."""
    katalog = tmp_path / "dane-uzytkownika"
    (katalog / "dane" / "logi").mkdir(parents=True)
    (katalog / "dane" / "logi" / "gui.log").write_text("start bez configu\n", encoding="utf-8")

    wynik = _zaloz(tmp_path, rejestr, katalog=katalog)

    assert wynik.plik_config == katalog / "config.toml"
    assert wynik.sciezka_bazy.is_file()
    assert (katalog / "dane" / "logi" / "gui.log").is_file()


def test_zalozenie_w_istniejacym_katalogu_buduje_w_jego_srodku(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cel istnieje (pusty katalog). Budowa idzie do `cel/.zakladanie`, a nie obok: obok katalog mógłby wypaść na
    innym systemie plików (dowiązanie, punkt montowania) i przenoszenie plików zawiodłoby. Przed poprawką obok
    powstawał `.<nazwa>.zakladanie`. Asercja o miejscu pada w chwili migracji."""
    katalog = tmp_path / "pusty"
    katalog.mkdir()
    podglad: list[tuple[bool, bool]] = []
    prawdziwe_migruj = inicjacja.db.migruj

    def migruj_z_podgladem(conn):
        podglad.append(((katalog / ".zakladanie").is_dir(), (tmp_path / ".pusty.zakladanie").exists()))
        return prawdziwe_migruj(conn)

    monkeypatch.setattr(inicjacja.db, "migruj", migruj_z_podgladem)

    wynik = _zaloz(tmp_path, rejestr, katalog=katalog)

    assert podglad == [(True, False)]
    assert wynik.plik_config == katalog / "config.toml"
    assert wynik.sciezka_bazy.is_file()
    assert not (katalog / ".zakladanie").exists()
    assert not (tmp_path / ".pusty.zakladanie").exists()


def test_resztka_zakladania_w_katalogu_nie_blokuje_ponowienia(tmp_path: Path, rejestr: Path) -> None:
    """Po przerwanym zakładaniu w środku katalogu zostaje `.zakladanie` z configiem. Ponowienie ma tę resztkę
    usunąć i założyć podmiot, a nie odmówić o niepustym katalogu. Przed poprawką odmawiało kodem
    `inicjacja.katalog_niepusty`."""
    katalog = tmp_path / "pusty"
    resztka = katalog / ".zakladanie"
    resztka.mkdir(parents=True)
    (resztka / "config.toml").write_text("resztka po przerwaniu\n", encoding="utf-8")

    wynik = _zaloz(tmp_path, rejestr, katalog=katalog)

    assert wynik.plik_config.read_text(encoding="utf-8") != "resztka po przerwaniu\n"
    assert wynik.sciezka_bazy.is_file()
    assert not resztka.exists()


def test_przerwane_zalozenie_da_sie_powtorzyc_w_tym_samym_katalogu(
    tmp_path: Path, rejestr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pierwsza próba pada w migracji (`RuntimeError`), druga w tym samym katalogu ma się udać.
    Przed poprawką config i baza zostawały w katalogu docelowym, więc ponowienie odmawiało
    kodem `inicjacja.katalog_niepusty`. Oczekiwane po pierwszej próbie: brak `config.toml`
    i brak katalogu `.nowa.zakladanie` obok; druga próba: config i baza w katalogu docelowym."""
    prawdziwe_migruj = inicjacja.db.migruj
    wywolania: list[object] = []

    def migruj_padajaca_raz(conn):
        wywolania.append(conn)
        if len(wywolania) == 1:
            raise RuntimeError("awaria migracji")
        return prawdziwe_migruj(conn)

    monkeypatch.setattr(inicjacja.db, "migruj", migruj_padajaca_raz)
    katalog = tmp_path / "podmioty" / "nowa"

    with pytest.raises(RuntimeError, match="awaria migracji"):
        _zaloz(tmp_path, rejestr, katalog=katalog)

    assert not (katalog / "config.toml").exists()
    assert not (katalog.parent / ".nowa.zakladanie").exists()
    assert rejestr_podmiotow.wczytaj(rejestr) == ()

    wynik = _zaloz(tmp_path, rejestr, katalog=katalog)

    assert wynik.plik_config == katalog / "config.toml"
    assert wynik.plik_config.is_file()
    assert wynik.sciezka_bazy.is_file()
    assert wynik.sciezka_bazy.is_relative_to(katalog)
    assert not (katalog.parent / ".nowa.zakladanie").exists()


@pytest.mark.parametrize(
    "plik",
    [
        Path("dane") / "eksport" / "kpir-2026.csv",
        Path("dane") / "eliczydlo.db",
        Path("dane") / "logi" / ".." / "inne.txt",
        Path("notatki.txt"),
    ],
)
def test_inna_zawartosc_niz_log_okna_nadal_blokuje_zalozenie(
    tmp_path: Path, rejestr: Path, plik: Path
) -> None:
    katalog = tmp_path / "dane-uzytkownika"
    (katalog / "dane" / "logi").mkdir(parents=True)
    cel = katalog / plik
    cel.parent.mkdir(parents=True, exist_ok=True)
    cel.write_text("x", encoding="utf-8")

    with pytest.raises(InicjacjaError, match="nie jest pusty"):
        _zaloz(tmp_path, rejestr, katalog=katalog)

    assert not (katalog / "config.toml").exists()


# --------------------------------------------------------------------------
# Szablon zależny od platformy
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("platforma", "system", "zrodlo"),
    [
        ("win32", "schtasks", "dpapi"),
        ("linux", "systemd", "systemd-credentials"),
    ],
)
def test_szablon_wybiera_harmonogram_i_sekrety_wedlug_platformy(
    tmp_path: Path, platforma: str, system: str, zrodlo: str
) -> None:
    """Oczekiwane wartości są z decyzji o szablonie (laptop: Harmonogram
    zadań Windows i DPAPI; Linux: timery systemd i poświadczenia systemd),
    nie z funkcji testowanej.

    Dowodem jest plik: `config.toml` czytany przez tomllib ma te wartości,
    a jego konsumenci (`harmonogram`, `sekrety`) je przyjmują. Podmiot nie
    zaczyna więc życia z wpisem, który program odmówi przy pierwszym użyciu."""
    import tomllib

    tresc = inicjacja.zbuduj_config(
        forma_prawna="jdg",
        nazwa="Nowa Firma Jan Kowalski",
        nip=NIP_NOWY,
        data_rozpoczecia=DATA_STARTU,
        sekrety_katalog="sekrety",
        platforma=platforma,
    )
    plik = tmp_path / "config.toml"
    plik.write_text(tresc, encoding="utf-8", newline="\n")

    dane = tomllib.loads(tresc)
    assert dane["harmonogram"]["system"] == system
    assert dane["sekrety"]["zrodlo"] == zrodlo

    cfg = core_config.wczytaj(sciezka_config=plik)
    assert harmonogram.system_harmonogramu(cfg) == system
    assert sekrety.zrodlo_sekretow(cfg) == zrodlo


def test_nazwa_z_cudzyslowem_i_ukosnikiem_daje_config_ktory_sie_czyta(
    tmp_path: Path, rejestr: Path
) -> None:
    """Cudzysłów i ukośnik wsteczny w nazwie są ucieczkami TOML. Przed poprawką
    szablon wstawiał nazwę surowo, `config.toml` nie dawał się wczytać
    (TOMLDecodeError), a katalog z uszkodzonym configiem blokował następne próby."""
    nazwa = 'Firma "Alfa" \\ sp. z o.o.'
    wynik = _zaloz(tmp_path, rejestr, nazwa=nazwa)

    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.firma_nazwa == 'Firma "Alfa" \\ sp. z o.o.'


def test_nazwa_ktorej_toml_nie_przyjmie_odmawia_przed_katalogiem(
    tmp_path: Path, rejestr: Path
) -> None:
    """Znak DEL (U+007F) TOML odrzuca w napisie. Odmowa ma paść przed `mkdir`,
    bo podmiot bez configu to stan pośredni, którego procedura nie zostawia."""
    with pytest.raises(InicjacjaError) as e:
        _zaloz(tmp_path, rejestr, nazwa="Firma\x7f")

    assert "config.toml" in str(e.value)
    assert not (tmp_path / "podmioty").exists()


def test_spolka_cywilna_prowadzi_kpir_spolki_i_wpisuje_wspolnikow(
    tmp_path: Path, rejestr: Path
) -> None:
    """Spółka cywilna prowadzi KPiR, więc procedura idzie gałęzią KPiR, ale PIT
    płacą wspólnicy od swoich udziałów. Lista czynności ma ich wymienić przed
    zaliczkami i nie zostawiać tego tekstowi jednoosobowej działalności."""
    wynik = _zaloz(
        tmp_path,
        rejestr,
        katalog=tmp_path / "podmioty" / "cywilna",
        nazwa="Spółka Cywilna Alfa",
        forma_prawna="sp_cywilna",
    )

    assert wynik.rodzaj_ksiegi == "kpir"
    czynnosci = wynik.czynnosci_wlasciciela
    wspolnicy = [c for c in czynnosci if "spolka wspolnik dodaj" in c]
    assert len(wspolnicy) == 1
    assert "--forma liniowy albo skala" in wspolnicy[0]
    assert "spolka zaliczki policz" in wspolnicy[0]
    assert any(c.startswith("Wprowadź spis z natury") for c in czynnosci)
    assert not any("ksiegi okres otworz" in c for c in czynnosci)
    assert not any("ksiegi konto" in c for c in czynnosci)
