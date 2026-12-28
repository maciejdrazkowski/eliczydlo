"""Rejestr podmiotów — spis, który musi żyć POZA bazami (
punkt 1).

Powód istnienia tego pliku w jednym zdaniu: baza podmiotu wie wyłącznie
o sobie i odmawia otwarcia, gdy trafi na cudzy NIP, więc pytanie „jakie
podmioty w ogóle istnieją" nie ma w niej odpowiedzi. Testy niżej mierzą
trzy rzeczy: że rejestr rzeczywiście leży poza katalogami podmiotów, że
odmawia wpisów sprzecznych i że nie milczy, gdy nie umie się odczytać.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import InicjacjaError, RejestrError
from eliczydlo.core import sekrety as core_sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import inicjacja, rejestr_podmiotow
from tests.conftest import kontekst_testowy

NIP_A = "1122003017"
NIP_B = "1132988888"


def _rejestr(tmp_path: Path) -> Path:
    return tmp_path / "rejestr" / "podmioty.toml"


def test_nieistniejacy_rejestr_to_pusty_spis_a_nie_blad(tmp_path: Path) -> None:
    """Instalacja sprzed rejestru jest stanem NORMALNYM — właściciel ma
    dziś jeden podmiot i żadnego pliku rejestru. Odmowa w tym miejscu
    zablokowałaby program czemuś, co działa."""
    assert rejestr_podmiotow.wczytaj(_rejestr(tmp_path)) == ()


def test_uszkodzony_rejestr_konczy_sie_odmowa_z_instrukcja(tmp_path: Path) -> None:
    """Pusta lista z uszkodzonego pliku znaczyłaby „nie masz podmiotów"
    tam, gdzie prawdą jest „nie umiem odczytać, jakie masz" — a to jest
    różnica między instrukcją a przemilczeniem."""
    plik = _rejestr(tmp_path)
    plik.parent.mkdir(parents=True)
    plik.write_text("to nie jest [[ TOML", encoding="utf-8")

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.wczytaj(plik)

    assert "podmiot zarejestruj" in str(e.value), (
        "odmowa ma powiedzieć, czym rejestr odbudować"
    )


def test_rejestr_zapisany_w_cp1250_konczy_sie_odmowa_z_instrukcja(tmp_path: Path) -> None:
    """Ręczna edycja w innym kodowaniu (cp1250, np. nazwa „Spółka”) to uszkodzony rejestr, a nie błąd
    dekodowania: odmowa ma wskazać plik i sposób naprawy, bez surowego `UnicodeDecodeError`."""
    plik = _rejestr(tmp_path)
    plik.parent.mkdir(parents=True)
    plik.write_bytes('[[podmiot]]\nentity_id = "1122003017"\nnazwa = "Spółka"\nconfig = "/x/config.toml"\n'.encode("cp1250"))

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.wczytaj(plik)

    assert str(plik) in str(e.value)
    assert "podmiot zarejestruj" in str(e.value)


def test_wpis_bez_wymaganych_pol_konczy_sie_odmowa(tmp_path: Path) -> None:
    plik = _rejestr(tmp_path)
    plik.parent.mkdir(parents=True)
    plik.write_text('[[podmiot]]\nentity_id = "1122003017"\n', encoding="utf-8")

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.wczytaj(plik)

    assert "nazwa" in str(e.value)
    assert "config" in str(e.value)


def test_dopisany_podmiot_wraca_z_bezwzgledna_sciezka_configu(tmp_path: Path) -> None:
    """Ścieżka względna byłaby względem czegoś — a rejestr czyta się z
    katalogu roboczego, którego nie kontroluje (zadanie Harmonogramu
    Windows startuje w jeszcze innym)."""
    plik = _rejestr(tmp_path)
    katalog_a = tmp_path / "firma-a"
    katalog_a.mkdir()
    (katalog_a / "config.toml").write_text("", encoding="utf-8")

    poprzedni = Path.cwd()
    os.chdir(katalog_a)
    try:
        rejestr_podmiotow.dopisz(NIP_A, "Firma A", Path("config.toml"), sciezka=plik)
    finally:
        os.chdir(poprzedni)

    (wpis,) = rejestr_podmiotow.wczytaj(plik)
    assert wpis.plik_config.is_absolute()
    assert wpis.plik_config == (katalog_a / "config.toml").resolve()


def test_dwa_podmioty_zyja_w_jednym_rejestrze(tmp_path: Path) -> None:
    plik = _rejestr(tmp_path)
    rejestr_podmiotow.dopisz(
        NIP_A, "Firma A", tmp_path / "firma-a" / "config.toml", sciezka=plik
    )
    rejestr_podmiotow.dopisz(
        NIP_B, "Firma B", tmp_path / "firma-b" / "config.toml", sciezka=plik
    )

    wpisy = rejestr_podmiotow.wczytaj(plik)

    assert [w.entity_id for w in wpisy] == [NIP_A, NIP_B]
    assert len({w.plik_config for w in wpisy}) == 2


def test_rejestr_lezy_poza_katalogami_podmiotow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sedno: spis, który leży w katalogu jednej z firm, znika
    razem z nią i zakłada, że ta firma jest w jakimś sensie pierwsza.

    Test zakłada dwa podmioty procedurą `zaloz_podmiot` BEZ wskazania
    rejestru, więc zapis idzie tam, dokąd program sam kieruje spis. Sprawdza
    wprost, że to jest domyślny plik (`sciezka_rejestru()`), że fizycznie
    tam powstał i że leży poza katalogami obu firm. Test, który sprawdza
    tylko własne ścieżki, nie pilnuje tej reguły."""
    monkeypatch.delenv(rejestr_podmiotow.ZMIENNA_REJESTR)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    katalog_a = tmp_path / "firma-a"
    katalog_b = tmp_path / "firma-b"

    inicjacja.zaloz_podmiot(
        katalog_a,
        kontekst=kontekst_testowy("rejestr: podmiot A", nip=NIP_A),
        nip=NIP_A,
        nazwa="Firma A",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    inicjacja.zaloz_podmiot(
        katalog_b,
        kontekst=kontekst_testowy("rejestr: podmiot B", nip=NIP_B),
        nip=NIP_B,
        nazwa="Firma B",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )

    plik = rejestr_podmiotow.sciezka_rejestru()
    assert plik == tmp_path / "appdata" / "eliczydlo" / "podmioty.toml"
    assert plik.is_file(), "zakładanie podmiotu ma zapisać domyślny rejestr"
    assert [w.entity_id for w in rejestr_podmiotow.wczytaj()] == [NIP_A, NIP_B]
    assert katalog_a not in plik.parents
    assert katalog_b not in plik.parents


def test_drugi_wpis_na_ten_sam_nip_konczy_sie_odmowa(tmp_path: Path) -> None:
    """Jeden NIP to jedna baza (`CHECK (id = 1)` w migracji 0016). Dwa
    wpisy na jeden NIP dałyby przełącznikowi podmiotu dwie
    pozycje prowadzące do dwóch RÓŻNYCH baz tej samej firmy.

    MUTACJA-DOWOD: celem jest gałąź `if wpis.entity_id ==
    entity_id: raise` w `uslugi.rejestr_podmiotow.dopisz` — jej usunięcie
    czerwieni ten test i tylko jego."""
    plik = _rejestr(tmp_path)
    rejestr_podmiotow.dopisz(NIP_A, "Firma A", tmp_path / "a" / "config.toml", sciezka=plik)

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.dopisz(
            NIP_A, "Firma A bis", tmp_path / "a-bis" / "config.toml", sciezka=plik
        )

    assert NIP_A in str(e.value)
    assert str(tmp_path / "a" / "config.toml") in str(e.value), (
        "odmowa ma powiedzieć, GDZIE leży już zarejestrowany podmiot"
    )
    assert len(rejestr_podmiotow.wczytaj(plik)) == 1


def test_drugi_wpis_na_ten_sam_config_konczy_sie_odmowa(tmp_path: Path) -> None:
    """Druga strona tego samego błędu: jeden `config.toml` opisuje
    dokładnie jeden podmiot, więc dwa NIP-y na jeden plik to spis, który
    pokazuje dwie firmy tam, gdzie jest jedna baza."""
    plik = _rejestr(tmp_path)
    config = tmp_path / "a" / "config.toml"
    rejestr_podmiotow.dopisz(NIP_A, "Firma A", config, sciezka=plik)

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.dopisz(NIP_B, "Firma B", config, sciezka=plik)

    assert NIP_A in str(e.value)
    assert len(rejestr_podmiotow.wczytaj(plik)) == 1


def test_sciezka_z_odwrotnymi_ukosnikami_wraca_bez_uszkodzenia(tmp_path: Path) -> None:
    """`C:\\firma\\config.toml` zapisane dosłownie w cudzysłowie TOML-a
    daje `\\f` — poprawny escape o zupełnie innym znaczeniu. Ten test
    jest o tym, że ścieżka wraca ta sama, którą weszła."""
    plik = _rejestr(tmp_path)
    config = tmp_path / "firma z nazwą" / "config.toml"
    rejestr_podmiotow.dopisz(NIP_A, 'Firma "A" \\ sp. z o.o.', config, sciezka=plik)

    (wpis,) = rejestr_podmiotow.wczytaj(plik)

    assert wpis.plik_config == config.resolve()
    assert wpis.nazwa == 'Firma "A" \\ sp. z o.o.'


def test_wpis_dla_configu_wskazuje_biezacy_podmiot(tmp_path: Path) -> None:
    """Okno i `podmiot lista` muszą umieć powiedzieć, KTÓRY z
    wypisanych podmiotów jest tym otwartym — bez porównywania napisów po
    stronie widoku."""
    plik = _rejestr(tmp_path)
    config_a = tmp_path / "a" / "config.toml"
    rejestr_podmiotow.dopisz(NIP_A, "Firma A", config_a, sciezka=plik)
    rejestr_podmiotow.dopisz(NIP_B, "Firma B", tmp_path / "b" / "config.toml", sciezka=plik)

    trafiony = rejestr_podmiotow.wpis_dla_configu(config_a, sciezka=plik)
    nietrafiony = rejestr_podmiotow.wpis_dla_configu(tmp_path / "c" / "config.toml", sciezka=plik)

    assert trafiony is not None and trafiony.entity_id == NIP_A
    assert nietrafiony is None


def test_domyslna_sciezka_rejestru_idzie_za_zmienna_srodowiskowa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten sam wzorzec pierwszeństwa co `ELICZYDLO_CONFIG`: jawne
    wskazanie przebija wartość domyślną. Bez tego druga instalacja na tej
    samej maszynie (i każdy test przechodzący przez CLI) pisałaby do
    rejestru właściciela."""
    wskazany = tmp_path / "gdzie-indziej" / "podmioty.toml"
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(wskazany))

    assert rejestr_podmiotow.sciezka_rejestru() == wskazany

    monkeypatch.delenv(rejestr_podmiotow.ZMIENNA_REJESTR)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

    domyslna = rejestr_podmiotow.sciezka_rejestru()
    assert domyslna == tmp_path / "appdata" / "eliczydlo" / "podmioty.toml"
    assert domyslna.name == "podmioty.toml"


def test_zapis_poza_katalog_tymczasowy_jest_pod_pytest_odmowiony(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bezpiecznik bliźniaczy do `core.db._czy_bezpiecznie_pod_pytest`
    (zob. `core.db`). Test, który zapomni wskazać
    `ELICZYDLO_REJESTR`, dopisałby podmiot do PRAWDZIWEGO rejestru
    właściciela — i zrobiłby to po cichu, bo zapis by się udał."""
    monkeypatch.setattr(
        rejestr_podmiotow, "sciezka_rejestru", lambda: Path.home() / "podmioty.toml"
    )

    with pytest.raises(RejestrError) as e:
        rejestr_podmiotow.dopisz(NIP_A, "Firma A", tmp_path / "a" / "config.toml")

    assert rejestr_podmiotow.ZMIENNA_REJESTR in str(e.value)


def test_zalozenie_w_katalogu_z_zyjacym_configiem_nie_kaze_usuwac_wpisu(tmp_path: Path) -> None:
    """Pomyłka w katalogu: wskazany katalog należy do firmy A, która ma config.toml i wpis w rejestrze. Odmowa
    mówi, czyj to katalog i że trzeba wskazać inny. Nie radzi usuwać wpisu, bo wyrzuciłoby firmę A z rejestru."""
    plik = _rejestr(tmp_path)
    katalog_a = tmp_path / "firma-a"
    katalog_a.mkdir()
    (katalog_a / "config.toml").write_text("# fikcyjny config firmy A\n", encoding="utf-8")
    rejestr_podmiotow.dopisz(NIP_A, "Firma A", katalog_a / "config.toml", sciezka=plik)

    with pytest.raises(InicjacjaError) as e:
        inicjacja.zaloz_podmiot(
            katalog_a,
            kontekst=kontekst_testowy("pomyłka katalogu", nip=NIP_B),
            nip=NIP_B,
            nazwa="Firma B",
            data_rozpoczecia=date(2026, 1, 1),
            forma_prawna="jdg",
            rejestr=plik,
        )

    assert e.value.kod == "inicjacja.config_juz_w_rejestrze"
    assert "usuń" not in str(e.value)
    assert str(katalog_a) in str(e.value)
    assert [w.entity_id for w in rejestr_podmiotow.wczytaj(plik)] == [NIP_A]


def test_czynnosci_serwera_koncza_sie_wgraniem_posiwadczen_i_restartem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Na serwerze certyfikat i hasło są zaszyfrowane, ale jednostka czyta je dopiero po wgraniu poświadczeń
    (drop-in) i restarcie workera. Lista czynności ma oba polecenia, bo bez nich wysyłka do KSeF nie znajdzie certyfikatu."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Firma A", "nip": NIP_A, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )
    monkeypatch.setattr(core_sekrety, "zrodlo_sekretow", lambda _cfg: core_sekrety.ZRODLO_SYSTEMD)

    czynnosci = inicjacja._czynnosci_sekretow(cfg, tmp_path / "config.toml")

    assert len(czynnosci) == 3
    assert "bash /usr/local/src/eliczydlo/deploy/instaluj.sh poswiadczenia" in czynnosci[2]
    assert "systemctl restart eliczydlo-worker" in czynnosci[2]
