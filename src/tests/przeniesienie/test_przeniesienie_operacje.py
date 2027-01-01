"""Operacje przeniesienia: rejestr, osobny proces, raport bez zmian i odtworzenie kopii.

Wartości oczekiwane są wpisane ręcznie, nie liczone kodem. Funkcje przelaczenia i odtworzenia są
podmieniane tam, gdzie test sprawdza przekazanie danych, a nie przebieg przełączenia.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.operacje.deklaracja import StanWykonania, Zakres
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.przeniesienie import operacje, przelaczenie
from eliczydlo.przeniesienie.cofniecie import PolecenieCofnij
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.przeniesienie.operacje import (
    COFNIJ,
    ODTWORZ_KOPIE,
    SPRAWDZ,
    WYKONAJ,
    ZATWIERDZ,
    OdtworzKopie,
    PodgladOdtworzenia,
    Sprawdz,
    Zatwierdz,
)
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import StanZnacznika, Znacznik, sciezka_starej, zapisz_znacznik

NAZWA_KOPII = "ksiegi-kopia-2026-12-15T10-00-00-000000Z.sqlite"


def _kontekst(katalog: Path, *, potwierdzony: str | None = None) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC)),
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
        potwierdzony_podglad=potwierdzony,
    )


def _podglad_odtworzenia(k: KontekstProgramu, polecenie: OdtworzKopie) -> PodgladOdtworzenia:
    potwierdzenie_operacji = ODTWORZ_KOPIE.potwierdzenie
    assert potwierdzenie_operacji is not None
    return potwierdzenie_operacji.podglad(k, polecenie)


def _firma(katalog: Path) -> Path:
    """Konfiguracja wskazuje stary plik, a w katalogu kopii leży jedna poprawna kopia nowych ksiąg."""
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "config.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    kopie = katalog / "kopie-ksiag"
    kopie.mkdir()
    # Kopia ma prawdziwy schemat, bo odtworzenie czyta z niej ślad w wykonanie_operacji, jak w firmie.
    conn = otworz(kopie / NAZWA_KOPII)
    try:
        migruj(conn, teraz=datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
    finally:
        conn.close()
    return katalog


def test_rejestr_zawiera_piec_operacji_przeniesienia() -> None:
    kluczy = {
        "przeniesienie.sprawdz",
        "przeniesienie.zatwierdz",
        "przeniesienie.wykonaj",
        "przeniesienie.cofnij",
        "przeniesienie.odtworz_kopie",
    }
    for klucz in kluczy:
        assert REJESTR.operacja(klucz).zakres is Zakres.PROGRAM
    assert REJESTR.operacja("przeniesienie.cofnij") is COFNIJ


def test_wykonanie_przelaczenia_i_odtworzenia_idzie_w_osobnym_procesie() -> None:
    # Strona dostaje odmowę operacje.osobny_proces z tej flagi, a sam podgląd zostaje dostępny
    assert WYKONAJ.osobny_proces is True
    assert COFNIJ.osobny_proces is True
    assert ODTWORZ_KOPIE.osobny_proces is True
    assert SPRAWDZ.osobny_proces is False
    assert ZATWIERDZ.osobny_proces is False


def test_przelaczenie_ma_krok_potwierdzenia_z_przyciskiem() -> None:
    assert WYKONAJ.potwierdzenie is not None
    assert WYKONAJ.potwierdzenie.przycisk == "Przełącz"


def test_sprawdz_oddaje_raport_z_przelaczenia_bez_zmian(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raport = Raport(
        skrot="abc",
        zgodny=True,
        pelny=True,
        brakujace_moduly=(),
        tabele=(),
        kontrole=(),
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
    )
    wywolania: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def falszywe_sprawdz(k: KontekstProgramu, wybory: object, **kwargs: object) -> Raport:
        wywolania.append(((k, wybory), kwargs))
        return raport

    monkeypatch.setattr(operacje.przelaczenie, "sprawdz", falszywe_sprawdz)
    wynik = SPRAWDZ.wykonaj(_kontekst(tmp_path), Sprawdz(wybory=(), podglad=True))

    assert wynik is raport
    assert wywolania[0][1] == {"podglad": True}
    # Bez odpowiedzi i bez podglądu sprawdzenie idzie z pustymi wyborami i bez podglądu
    SPRAWDZ.wykonaj(_kontekst(tmp_path), Sprawdz(wybory=None, podglad=None))
    assert wywolania[1][0][1] == ()
    assert wywolania[1][1] == {"podglad": False}


def test_zatwierdz_przekazuje_skrot_i_wybory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania: list[tuple[str, tuple[object, ...]]] = []

    def falszywe_zatwierdz(k: KontekstProgramu, skrot: str, wybory: tuple[object, ...]) -> None:
        wywolania.append((skrot, wybory))

    monkeypatch.setattr(operacje.przelaczenie, "zatwierdz", falszywe_zatwierdz)
    wynik = ZATWIERDZ.wykonaj(_kontekst(tmp_path), Zatwierdz(skrot="s1", wybory=()))

    assert wynik.skrot == "s1"
    assert wywolania == [("s1", ())]
    ZATWIERDZ.wykonaj(_kontekst(tmp_path), Zatwierdz(skrot="s2", wybory=None))
    assert wywolania[-1] == ("s2", ())


def test_odtworzenie_bez_potwierdzenia_nic_nie_robi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    firma = _firma(tmp_path)
    wywolania: list[object] = []
    monkeypatch.setattr(operacje, "odtworz_kopie", lambda *args, **kwargs: wywolania.append(args))

    with pytest.raises(Odmowa) as blad:
        ODTWORZ_KOPIE.wykonaj(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert blad.value.kod == "potwierdzenie.brak"
    assert wywolania == []


def test_odtworzenie_z_potwierdzeniem_zaklada_baze_z_wybranej_kopii(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    firma = _firma(tmp_path)
    polecenie = OdtworzKopie(kopia=NAZWA_KOPII)
    podglad = _podglad_odtworzenia(_kontekst(firma), polecenie)
    wywolania: list[tuple[Path, Path, dict[str, object]]] = []

    def falszywe_odtworz(stara: Path, kopia: Path, zegar: object, **kwargs: object) -> None:
        wywolania.append((stara, kopia, kwargs))

    monkeypatch.setattr(operacje, "odtworz_kopie", falszywe_odtworz)
    k = _kontekst(firma, potwierdzony=potwierdzenie.skrot(podglad))
    wynik = ODTWORZ_KOPIE.wykonaj(k, polecenie)

    assert wynik.kopia == NAZWA_KOPII
    assert [(stara, kopia) for stara, kopia, _ in wywolania] == [
        (firma / "eliczydlo.db", firma / "kopie-ksiag" / NAZWA_KOPII)
    ]
    # Wiersze zamykane z kopii dostają to polecenie i osobę z wykonania, a ślad idzie do nowej bazy.
    assert set(wywolania[0][2]) == {"id_polecenia", "osoba", "wejscie", "slad"}
    assert wywolania[0][2]["slad"] is not None


def test_odtworzenie_czyta_katalog_kopii_wskazany_w_configu(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    (firma / "config.toml").write_text(
        '[sciezki]\nbaza_danych = "eliczydlo.db"\n\n[backup]\nzrzuty_katalog_lokalny = "archiwum"\n',
        encoding="utf-8",
    )
    (firma / "archiwum").mkdir()
    (firma / "kopie-ksiag" / NAZWA_KOPII).rename(firma / "archiwum" / NAZWA_KOPII)

    podglad = _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert podglad.kopia == NAZWA_KOPII


def test_podglad_odtworzenia_pokazuje_nowa_baze_i_czas_kopii(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    podglad = _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert podglad.skutki[0] == f"Nowa baza eliczydlo.ksiegi.sqlite powstanie z kopii {NAZWA_KOPII}."
    assert podglad.utworzono == "2026-12-15T10:00:00+00:00"
    # Kopia bez żadnego zapisu ma puste tabele, więc ostatniego wpisu nie ma.
    assert podglad.ostatni_wpis == "brak wpisów"


def test_podglad_odtworzenia_pokazuje_date_ostatniego_wpisu_przed_potwierdzeniem(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    with sqlite3.connect(firma / "kopie-ksiag" / NAZWA_KOPII) as kopia:
        kopia.execute("CREATE TABLE zdarzenie (id INTEGER PRIMARY KEY, utworzono TEXT NOT NULL)")
        kopia.execute("INSERT INTO zdarzenie (utworzono) VALUES ('2026-12-20T18:45:00.000Z')")

    podglad = _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert podglad.ostatni_wpis == "2026-12-20T18:45:00+00:00"


def test_odtworzenie_nie_bierze_starego_zrzutu_za_kopie(tmp_path: Path) -> None:
    # Zrzut starego programu w katalogu kopii nie jest kopią nowych ksiąg, więc nie da się go odtworzyć.
    firma = _firma(tmp_path)
    (firma / "kopie-ksiag" / "eliczydlo-1122004005-20261215T100000Z.db").write_bytes(b"zrzut starego programu")

    with pytest.raises(Odmowa) as blad:
        _podglad_odtworzenia(
            _kontekst(firma), OdtworzKopie(kopia="eliczydlo-1122004005-20261215T100000Z.db")
        )

    assert blad.value.kod == "przeniesienie.kopia_nieznana"


def test_zagubiona_nowa_baza_podaje_katalog_kopii_z_configu(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    (firma / "config.toml").write_text(
        '[sciezki]\nbaza_danych = "eliczydlo.db"\n\n[backup]\nzrzuty_katalog_lokalny = "archiwum"\n',
        encoding="utf-8",
    )
    zapisz_znacznik(
        firma / "eliczydlo.db",
        Znacznik(
            stan=StanZnacznika.PRZELACZONO,
            czas=None,
            id_polecenia=None,
            stary_rozmiar=None,
            stary_zmieniono_ns=None,
            wal_rozmiar=None,
            wal_zmieniono_ns=None,
        ),
    )

    with pytest.raises(Odmowa) as blad:
        COFNIJ.wykonaj(_kontekst(firma), PolecenieCofnij())

    assert blad.value.kod == "przeniesienie.zagubiona"
    assert blad.value.co_dalej == f"Odtwórz księgi z kopii w katalogu {firma / 'archiwum'} albo zwróć plik na miejsce."


def test_podglad_odtworzenia_odmawia_nieznanej_kopii(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    brakujaca = "ksiegi-kopia-2099-01-01T00-00-00-000000Z.sqlite"

    with pytest.raises(Odmowa) as blad:
        _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=brakujaca))

    assert blad.value.kod == "przeniesienie.kopia_nieznana"


def test_podglad_odmawia_gdy_nowa_baza_jest_sprawna(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    with sqlite3.connect(firma / "eliczydlo.ksiegi.sqlite") as nowa:
        nowa.execute("CREATE TABLE przeniesienie_ksiag (id INTEGER PRIMARY KEY, id_polecenia TEXT)")

    with pytest.raises(Odmowa) as blad:
        _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert blad.value.kod == "baza.nowa_baza_sprawna"


def _zawartosc(katalog: Path) -> dict[str, bytes]:
    return {p.relative_to(katalog).as_posix(): p.read_bytes() for p in katalog.rglob("*") if p.is_file()}


def test_podglad_odmawia_firmy_cofnietej_do_starego_programu_bez_zmian(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    stara = firma / "eliczydlo.db"
    stara.write_bytes(b"stara baza")
    zapisz_znacznik(
        stara,
        Znacznik(
            stan=StanZnacznika.COFNIETO,
            czas=None,
            id_polecenia=None,
            stary_rozmiar=None,
            stary_zmieniono_ns=None,
            wal_rozmiar=None,
            wal_zmieniono_ns=None,
        ),
    )
    przed = _zawartosc(firma)

    with pytest.raises(Odmowa) as blad:
        _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert blad.value.kod == "firma.w_starym_programie"
    assert _zawartosc(firma) == przed


def test_podglad_z_goracym_dziennikiem_nowej_bazy_odmawia_i_zostawia_zatwierdzony_wpis(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    nowa = firma / "eliczydlo.ksiegi.sqlite"
    dziennik = nowa.with_name(nowa.name + "-journal")
    zywa = firma / "zywa.sqlite"
    conn = sqlite3.connect(zywa, isolation_level=None)
    try:
        conn.execute("CREATE TABLE zapis (id INTEGER PRIMARY KEY, kwota_gr INTEGER NOT NULL)")
        conn.execute("INSERT INTO zapis (kwota_gr) VALUES (123000)")
        conn.execute("PRAGMA cache_size = 10")
        conn.execute("BEGIN IMMEDIATE")
        for kwota in range(20000):
            conn.execute("INSERT INTO zapis (kwota_gr) VALUES (?)", (kwota,))
        # Kopia plików w otwartej transakcji po zrzuceniu stron to przerwany zapis: dziennik jest gorący.
        shutil.copyfile(zywa, nowa)
        shutil.copyfile(zywa.with_name(zywa.name + "-journal"), dziennik)
        conn.execute("ROLLBACK")
    finally:
        conn.close()
    assert dziennik.exists()
    przed = _zawartosc(firma)

    with pytest.raises(Odmowa) as blad:
        _podglad_odtworzenia(_kontekst(firma), OdtworzKopie(kopia=NAZWA_KOPII))

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    # Podgląd nic nie zmienia na dysku. Dziennik cofa się dopiero przy zwykłym otwarciu bazy poniżej.
    assert _zawartosc(firma) == przed
    polaczenie = sqlite3.connect(nowa)
    try:
        wiersze = polaczenie.execute("SELECT kwota_gr FROM zapis").fetchall()
    finally:
        polaczenie.close()
    assert wiersze == [(123000,)]


def test_bez_configu_kazda_operacja_przeniesienia_daje_odmowe(tmp_path: Path) -> None:
    # Decyzja 76: brak configu to odmowa dla użytkownika, a nie ValueError programu
    k = KontekstProgramu(
        katalog_danych=tmp_path,
        config=None,
        zegar=cast(Zegar, object()),
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
    )
    wywolania = (
        lambda: SPRAWDZ.wykonaj(k, Sprawdz(wybory=(), podglad=True)),
        lambda: ZATWIERDZ.wykonaj(k, Zatwierdz(skrot="s1", wybory=())),
        lambda: WYKONAJ.wykonaj(k, przelaczenie.PolecenieWykonaj(skrot_raportu="s1")),
        lambda: COFNIJ.wykonaj(k, PolecenieCofnij()),
        lambda: ODTWORZ_KOPIE.wykonaj(k, OdtworzKopie(kopia=NAZWA_KOPII)),
    )
    for wywolanie in wywolania:
        with pytest.raises(Odmowa) as blad:
            wywolanie()
        assert blad.value.kod == "operacje.bez_firmy"


def test_cofnij_ma_zapis_w_osobnym_procesie_z_krokiem_potwierdzenia_z_cofniecia() -> None:
    assert COFNIJ.zakres is Zakres.PROGRAM
    assert COFNIJ.polecenie is PolecenieCofnij
    assert COFNIJ.potwierdzenie is not None
    assert COFNIJ.cofniecie != ""


def test_cofnij_w_firmie_bez_przelaczenia_daje_odmowe(tmp_path: Path) -> None:
    firma = _firma(tmp_path)

    with pytest.raises(Odmowa) as blad:
        COFNIJ.wykonaj(_kontekst(firma), PolecenieCofnij())

    assert blad.value.kod == "przeniesienie.nie_przelaczona"


def test_wykonaj_przez_strone_daje_odmowe_osobny_proces(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    sr = Srodowisko(
        rejestr=REJESTR,
        zegar=Zegar(staly=datetime(2026, 12, 31, 23, 30, tzinfo=UTC)),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0123456789abcdef0123456789abcdef",
        katalog_danych=tmp_path,
        baza=sciezka_starej,
    )

    wynik = wykonaj(
        sr,
        Zlecenie(
            config=firma / "config.toml",
            wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.STRONA),
            op=WYKONAJ,
            dane=PolecenieWykonaj(skrot_raportu="0123456789abcdef"),
            id_polecenia="0123456789abcdef0123456789abcdef",
            skrot="0123456789abcdef",
        ),
    )

    # Strona pokazuje tylko podgląd, a przejście przez program wymaga osobnego procesu.
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.osobny_proces"
