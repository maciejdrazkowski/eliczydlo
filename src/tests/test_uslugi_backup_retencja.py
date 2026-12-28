"""Retencja zrzutów.

Retencja jest JEDYNĄ operacją w całym module backupu, która USUWA dane —
i jedyną, której błąd jest nieodwracalny poza programem. Dlatego testy tu
nie sprawdzają „czy funkcja działa", tylko trzy rzeczy, których złamanie
kończy się utratą kopii:

1. **Dno.** Katalog, w którym KAŻDY zrzut jest starszy niż próg wieku
   (miesiąc bez uruchamiania programu), nie ma prawa zostać pusty.
   Minimum liczy się po RÓŻNYCH DNIACH, nie po plikach — pula liczona po
   plikach jest rozbrajalna przez sam program.
2. **Kierunek.** Kasowane są NAJSTARSZE dni, nigdy najnowsze.
3. **Ślad.** Zniknięcie pliku bez wiersza w dzienniku jest
   nieodróżnialne od awarii dysku.

Daty są PODROBIONE w nazwach plików, nie w `mtime`: `_dzien_zrzutu` czyta
nazwę właśnie dlatego, że `mtime` przestawia się przy każdym
przeniesieniu pliku między nośnikami.

## Dowód mutacyjny

W `zastosuj_retencje` usuwamy pętlę „dopełnij pulę do
`MIN_DNI_ZACHOWANYCH` różnych dni" (jedna gałąź). Musi upaść dokładnie
`test_nigdy_nie_zostawia_mniej_niz_minimum_dni`, a
`test_kasuje_najstarsze_dni_nie_najnowsze` ma przejść — dlatego drugi z
nich ma zestaw, w którym o przetrwaniu najnowszych rozstrzyga sam próg
wieku.

Druga mutacja: w `zastosuj_retencje` zamieniamy
`finally` przy pętli kasowania na zwykły zapis PO pętli. Musi upaść
`test_blad_kasowania_zostawia_slad_po_faktycznie_usunietych` — dwa pliki
znikają, a dziennik milczy.

Trzecia: `dzien > granica_wieku` z powrotem na
`>=`. Musi upaść `test_okno_wieku_ma_dokladnie_prog_dni` — dzień odległy
o równo `PROG_RETENCJI_DNI` przeżywa, czyli okno trzyma 31 dni zamiast
30 z docstringu."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.bledy import BackupError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import backup as uslugi_backup

# `cfg`, `conn`, `kontekst` — te same wspólne fixture'y co w
# `test_uslugi_backup.py`; retencja pracuje na tej samej konfiguracji.
from tests.test_uslugi_backup import cfg, conn, kontekst  # noqa: F401

TERAZ = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)


def _podrob_zrzut(cfg: Konfiguracja, dzien: datetime, *, godzina: int = 3) -> Path:
    """Plik o nazwie, jaką dałby `core.backup.zrob_snapshot` tego dnia.

    Treść jest atrapą — retencja rozstrzyga wyłącznie po nazwie i nigdy
    nie otwiera zrzutu, więc prawdziwa baza w każdym z piętnastu plików
    testowałaby SQLite, nie retencję."""
    katalog = uslugi_backup.katalog_zrzutow_lokalnych(cfg)
    katalog.mkdir(parents=True, exist_ok=True)
    znacznik = dzien.strftime("%Y%m%d") + f"T{godzina:02d}0000Z"
    plik = katalog / f"eliczydlo-{cfg.firma_nip}-{znacznik}.db"
    plik.write_bytes(b"atrapa zrzutu")
    return plik


def _nazwy(cfg: Konfiguracja) -> set[str]:
    return {z.nazwa_pliku for z in uslugi_backup.lista_zrzutow(cfg)}


def _dni(cfg: Konfiguracja) -> set[str]:
    return {n.split("-")[2][:8] for n in _nazwy(cfg)}


def _wpisy_retencji(conn: sqlite3.Connection) -> list[dict]:
    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'backup_retencja' "
        "ORDER BY id"
    ).fetchall()
    return [json.loads(w[0]) for w in wiersze]


def test_przerwane_kasowanie_zapisuje_liste_przed_unlink_i_skasowane_po_drodze(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
):
    """Proces ginie w trakcie kasowania (tu `KeyboardInterrupt` przy drugim `unlink`). Dziennik ma pokazać, co
    retencja zamierzała usunąć, zanim pierwszy plik zniknął: wpis `backup_retencja_rozpoczeta` z dwiema nazwami.
    Wpis `backup_retencja` z plikiem skasowanym przed awarią też zostaje. Przed poprawką wpisu rozpoczęcia nie było.
    Dwa najstarsze zrzuty leżą poza oknem wieku, a pula ma już MIN_DNI_ZACHOWANYCH nowszych dni, więc tylko one idą do kasowania."""
    nowe = [_podrob_zrzut(cfg, TERAZ - timedelta(days=i)) for i in range(uslugi_backup.MIN_DNI_ZACHOWANYCH)]
    stary_1 = _podrob_zrzut(cfg, TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 10))
    stary_2 = _podrob_zrzut(cfg, TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 11))

    oryginalny_unlink = Path.unlink
    wywolania: list[str] = []

    def unlink_z_przerwaniem(self: Path, *args, **kwargs) -> None:
        wywolania.append(self.name)
        if len(wywolania) == 2:
            raise KeyboardInterrupt
        oryginalny_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink_z_przerwaniem)

    with pytest.raises(KeyboardInterrupt):
        uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    rozpoczete = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'backup_retencja_rozpoczeta'"
    ).fetchall()
    assert len(rozpoczete) == 1
    assert set(json.loads(rozpoczete[0][0])["do_usuniecia"]) == {stary_1.name, stary_2.name}
    assert _wpisy_retencji(conn) == [
        {
            "usuniete": [stary_1.name],
            "zostalo_dni": uslugi_backup.MIN_DNI_ZACHOWANYCH,
            "prog_dni": uslugi_backup.PROG_RETENCJI_DNI,
            "min_dni": uslugi_backup.MIN_DNI_ZACHOWANYCH,
        }
    ]
    assert nowe[0].exists()


# --- dno: nigdy nie zostawia mniej niż MIN_DNI_ZACHOWANYCH dni --------------


def test_nigdy_nie_zostawia_mniej_niz_minimum_dni(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Kryterium odbioru: 21 zrzutów z 12 dni (10 w najnowszym), WSZYSTKIE starsze niż
    próg wieku — zostaje dokładnie `MIN_DNI_ZACHOWANYCH` różnych dni, najnowszych.

    To jest przypadek „miesiąc bez uruchamiania programu": sam próg wieku
    nie chroni tu ani jednego pliku, więc jedyne, co stoi między
    właścicielem a pustym katalogiem, jest twarde dno."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 40)
    dni = [najstarszy + timedelta(days=i) for i in range(12)]
    # Najnowszy dzień ma DZIESIĘĆ zrzutów, każdy starszy dzień jeden. Minimum
    # liczone po plikach zachowałoby same zrzuty z najnowszego dnia (10 plików,
    # 1 dzień) i zgubiło resztę dni. Minimum liczone po dniach zostawia dni
    # 2..11 i kasuje tylko dni 0 i 1.
    for dzien in dni[:-1]:
        _podrob_zrzut(cfg, dzien)
    for godzina in range(10):
        _podrob_zrzut(cfg, dni[-1], godzina=godzina)
    assert len(_nazwy(cfg)) == 21
    assert len(_dni(cfg)) == 12

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    assert _dni(cfg) == {f"{dzien:%Y%m%d}" for dzien in dni[2:]}, (
        "retencja zeszła poniżej twardego dna albo zachowała złe dni; "
        f"zostały dni: {sorted(_dni(cfg))}"
    )
    assert len(_nazwy(cfg)) == 19
    assert {n.split("-")[2][:8] for n in usuniete} == {f"{dzien:%Y%m%d}" for dzien in dni[:2]}
    assert len(usuniete) == 2


def test_nie_kasuje_nic_gdy_dni_jest_dokladnie_minimum(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Dokładnie `MIN_DNI_ZACHOWANYCH` dni, wszystkie przeterminowane —
    nie ginie ani jeden plik i nie powstaje wpis w dzienniku (dziennik ma
    nieść zdarzenia, nie codzienne „nic nie zrobiłem")."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 60)
    for i in range(uslugi_backup.MIN_DNI_ZACHOWANYCH):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    przed = _nazwy(cfg)

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    assert usuniete == ()
    assert _nazwy(cfg) == przed
    assert _wpisy_retencji(conn) == []


# --- kierunek: giną najstarsze dni ------------------------------------------


def test_kasuje_najstarsze_dni_nie_najnowsze(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Osiem dni WEWNĄTRZ okna wieku i sześć dni starych.

    Zestaw jest dobrany tak, żeby o przetrwaniu najnowszych zrzutów
    rozstrzygał sam próg wieku, niezależnie od twardego dna — dzięki temu
    ten test przechodzi także po mutacji usuwającej dno, a upada wyłącznie
    ten, który dna pilnuje."""
    swieze = [TERAZ - timedelta(days=i) for i in range(8)]
    stare = [
        TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 10 + i)
        for i in range(6)
    ]
    for dzien in swieze + stare:
        _podrob_zrzut(cfg, dzien)
    najnowszy = f"{swieze[0]:%Y%m%d}"
    najstarszy = f"{stare[-1]:%Y%m%d}"

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    zostale_dni = _dni(cfg)
    assert najnowszy in zostale_dni, "zginął NAJNOWSZY zrzut — kierunek odwrócony"
    assert najstarszy not in zostale_dni, "najstarszy dzień przetrwał mimo nadmiaru"
    assert usuniete, "przy 14 dniach i minimum 10 coś skasować było trzeba"
    # KOMPLET ośmiu dni z okna wieku — o ich przetrwaniu rozstrzyga sam
    # próg wieku, nie twarde dno. Ta asercja jest tu celowo zamiast
    # „zostało dokładnie MIN_DNI_ZACHOWANYCH": liczba zachowanych dni
    # jest tezą testu dna, a ten test ma pilnować KIERUNKU i ma zostać
    # zielony także przy mutacji usuwającej dno (patrz docstring modułu).
    assert {f"{d:%Y%m%d}" for d in swieze} <= zostale_dni


def test_zrzuty_w_oknie_wieku_zostaja_nawet_gdy_jest_ich_dwadziescia(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Próg wieku jest warunkiem ZACHOWANIA, nie limitem: dwadzieścia dni
    z ostatnich trzydziestu zostaje w komplecie, choć minimum wynosi 10."""
    for i in range(20):
        _podrob_zrzut(cfg, TERAZ - timedelta(days=i))
    przed = _nazwy(cfg)

    assert (
        uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ) == ()
    )
    assert _nazwy(cfg) == przed


# --- ślad w dzienniku --------------------------------------------------------


def test_kasowanie_zostawia_wpis_z_lista_usunietych(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Zniknięcie pliku bez wiersza w dzienniku jest nieodróżnialne od
    awarii dysku. Asercja idzie na WIERSZ W TABELI, nie na napis."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    wpisy = _wpisy_retencji(conn)
    assert len(wpisy) == 1
    assert wpisy[0]["usuniete"] == list(usuniete)
    assert wpisy[0]["zostalo_dni"] == uslugi_backup.MIN_DNI_ZACHOWANYCH
    assert wpisy[0]["min_dni"] == uslugi_backup.MIN_DNI_ZACHOWANYCH
    assert wpisy[0]["prog_dni"] == uslugi_backup.PROG_RETENCJI_DNI
    # Każda skasowana nazwa naprawdę zniknęła z dysku — wpis w dzienniku
    # jest deklaracją, dopiero brak pliku jest dowodem (reguła 3).
    katalog = uslugi_backup.katalog_zrzutow_lokalnych(cfg)
    for nazwa in usuniete:
        assert not (katalog / nazwa).exists()


# --- cudze i próbne zrzuty poza zasięgiem ------------------------------------


def test_nie_rusza_zrzutow_innego_podmiotu(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """`core.backup.zrzut_nalezy_do` jest istniejącym zabezpieczeniem —
    ten test pilnuje, że retencja z niego KORZYSTA. Dwa configi potrafią
    wskazywać jeden katalog; skasowanie tam cudzej kopii byłoby usunięciem
    księgi firmy, której ten program w tej chwili nie prowadzi."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    obcy = (
        uslugi_backup.katalog_zrzutow_lokalnych(cfg)
        / "eliczydlo-9999999999-20200101T030000Z.db"
    )
    obcy.write_bytes(b"cudza ksiega")

    uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    assert obcy.exists(), "retencja skasowała zrzut innego podmiotu"


def test_katalog_probnych_jest_poza_pula(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Zrzut z „Testuj odtworzenie" / `backup sprawdz` nie liczy się do
    puli i nie jest przez retencję kasowany.

    Bez tego dziesięć sprawdzeń odtworzenia pod rząd w jednej sesji
    wypełniłoby pulę zrzutami z jednej godziny.
    """
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    probny = uslugi_backup.katalog_zrzutow_probnych(cfg)
    probny.mkdir(parents=True, exist_ok=True)
    plik_probny = probny / f"eliczydlo-{cfg.firma_nip}-20200101T030000Z.db"
    plik_probny.write_bytes(b"zrzut probny")

    uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    assert plik_probny.exists(), "retencja weszła do podkatalogu probne/"
    assert plik_probny.name not in _nazwy(cfg), (
        "zrzut probny widać na liście kopii — liczyłby się do puli"
    )


def test_dzien_czytany_z_nazwy_a_nie_z_mtime(cfg: Konfiguracja):
    """Zrzut przeniesiony z innego nośnika ma świeży `mtime`. Gdyby
    retencja liczyła dzień po `mtime`, uznałaby najstarszą kopię za
    najnowszą i skasowała właściwe pliki."""
    stary = _podrob_zrzut(cfg, datetime(2020, 1, 2, tzinfo=UTC))
    # `write_bytes` przed chwilą ustawiło `mtime` na TERAZ rzeczywiste.
    assert uslugi_backup._dzien_zrzutu(stary) == datetime(2020, 1, 2).date()


# --- droga produkcyjna: zrob_kopie woła retencję -----------------------------


def test_zrob_kopie_stosuje_retencje(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Retencja siedzi w `zrob_kopie`, więc dostają ją OBIE drogi naraz —
    przycisk w oknie i `backup zrzut` z konsoli (reguła 4). Test idzie
    drogą produkcyjną, bez `teraz` wstrzykniętego z boku: podrobione
    zrzuty są datowane w 2019 roku, więc są przeterminowane pod każdym
    prawdziwym zegarem."""
    for i in range(13):
        _podrob_zrzut(cfg, datetime(2019, 1, 1, tzinfo=UTC) + timedelta(days=i))

    uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)

    # 13 podrobionych + 1 nowy = 14 dni; zostaje minimum.
    assert len(_dni(cfg)) == uslugi_backup.MIN_DNI_ZACHOWANYCH
    assert len(_wpisy_retencji(conn)) == 1
    zrzuty_backup = conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'backup_zrzut'"
    ).fetchone()[0]
    assert zrzuty_backup == 1


def test_retencja_odmawia_przy_niezgodnym_podmiocie(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Operacja usuwająca dane przechodzi przez tę samą bramę podmiotu co
    każda inna mutacja — kopertą z cudzym NIP-em nie da się skasować
    kopii tego podmiotu."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    przed = _nazwy(cfg)
    obcy = Kontekst.nowy(entity_id="9999999999", source="test", reason="obcy")

    with pytest.raises(Exception):
        uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=obcy, teraz=TERAZ)

    assert _nazwy(cfg) == przed


# --- granica okna wieku: dokładnie PROG_RETENCJI_DNI dni ---------------------


def test_okno_wieku_ma_dokladnie_prog_dni(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """ docstring `zastosuj_retencje` obiecuje
    `PROG_RETENCJI_DNI` dni, a `>=` na granicy trzymało o jeden dzień za
    dużo.

    Zestaw jest dobrany tak, żeby o wyniku rozstrzygał WYŁĄCZNIE próg
    wieku: `MIN_DNI_ZACHOWANYCH` najświeższych dni wypełnia twarde dno
    samo z siebie, więc dno nie ma czego dopełniać i nie ratuje dnia
    granicznego."""
    for i in range(uslugi_backup.MIN_DNI_ZACHOWANYCH):
        _podrob_zrzut(cfg, TERAZ - timedelta(days=i))
    tuz_przed = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI - 1)
    na_granicy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI)
    _podrob_zrzut(cfg, tuz_przed)
    _podrob_zrzut(cfg, na_granicy)

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    zostale = _dni(cfg)
    assert f"{tuz_przed:%Y%m%d}" in zostale, (
        f"dzień odległy o {uslugi_backup.PROG_RETENCJI_DNI - 1} dni wypadł z "
        "okna — okno jest o dzień za krótkie"
    )
    assert f"{na_granicy:%Y%m%d}" not in zostale, (
        f"dzień odległy o równo {uslugi_backup.PROG_RETENCJI_DNI} dni przeżył "
        "— okno trzyma o jeden dzień za dużo (docstring mówi "
        f"{uslugi_backup.PROG_RETENCJI_DNI})"
    )
    assert len(usuniete) == 1


# --- błąd kasowania: ślad po tym, co ZDĄŻYŁO zniknąć ------------------------


def test_blad_kasowania_zostawia_slad_po_faktycznie_usunietych(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
):
    """`unlink` odmawia na TRZECIM pliku (uchwyt
    rclone po `--wyslij`, skaner antywirusowy, wolumen tylko do odczytu).

    Dwa pliki już zniknęły — i to jest cała stawka: zniknięcie kopii bez
    wiersza w `dziennik_zdarzen` jest nieodróżnialne od awarii dysku.
    Wiersz ma więc powstać także na tej drodze wyjścia i ma wymieniać
    DOKŁADNIE te dwa pliki, nie trzy zaplanowane.

    Druga teza: wyjątek wychodzi jako `BackupError`, nie goły
    `PermissionError`. `__main__._polecenie_backup_zrzut` łapie wyłącznie
    `BackupError`, więc zadanie nocne kończyło się tracebackiem — a
    `harmonogram sprawdz` liczy traceback tak samo jak zadanie, które w
    ogóle się nie uruchomiło."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    przed = _nazwy(cfg)

    prawdziwy_unlink = Path.unlink
    proby: list[str] = []

    def _unlink_odmawiajacy(self: Path, *args, **kwargs) -> None:
        proby.append(self.name)
        if len(proby) >= 3:
            raise PermissionError(13, "Plik otwarty przez inny proces")
        prawdziwy_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _unlink_odmawiajacy)

    with pytest.raises(BackupError) as zlapany:
        uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    monkeypatch.undo()
    assert len(proby) == 3, (
        "kasowanie miało dojść do trzeciego pliku i tam odmówić; "
        f"próby: {proby}"
    )
    # Dowód z dysku, nie z listy w pamięci: dwa pliki zniknęły, trzeci
    # został (reguła 3).
    zniknely = przed - _nazwy(cfg)
    assert zniknely == set(proby[:2])
    katalog = uslugi_backup.katalog_zrzutow_lokalnych(cfg)
    assert (katalog / proby[2]).exists(), "plik, na którym unlink odmówił, zniknął"

    wpisy = _wpisy_retencji(conn)
    assert len(wpisy) == 1, (
        "dwa zrzuty zniknęły BEZ ANI JEDNEGO wiersza w dzienniku — ubytek "
        "kopii nieodróżnialny od awarii dysku"
    )
    assert wpisy[0]["usuniete"] == proby[:2]

    # Nazwa pliku w komunikacie: bez niej właściciel nie wie, o który
    # uchwyt chodzi, a jest to jedyne miejsce, gdzie ta nazwa pada.
    assert proby[2] in str(zlapany.value)


def test_odmowa_na_pierwszym_pliku_nie_zostawia_pustego_wpisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
):
    """Druga strona tej samej reguły: gdy nie zniknął ANI JEDEN plik,
    wiersza nie ma. Dziennik niesie zdarzenia, nie codzienne „nic nie
    zrobiłem" — o braku skutku mówi wtedy sam `BackupError`."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))
    przed = _nazwy(cfg)

    def _unlink_odmawiajacy(self: Path, *args, **kwargs) -> None:
        raise PermissionError(13, "Plik otwarty przez inny proces")

    monkeypatch.setattr(Path, "unlink", _unlink_odmawiajacy)

    with pytest.raises(BackupError):
        uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    monkeypatch.undo()
    assert _nazwy(cfg) == przed
    assert _wpisy_retencji(conn) == []


def test_usuniete_przez_retencje_czyta_wiersz_tego_polecenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """ [WAŻNE]: czytnik wiersza `backup_retencja` mieszka
    w `uslugi.backup`, żeby wołały go OBIE drogi — `backup zrzut` z
    konsoli i przycisk „+ Utwórz kopię" w oknie (reguła 4).

    Filtr po `command_id` jest tezą, nie ozdobą: bez niego ekran pokazałby
    listę z POPRZEDNIEJ kopii."""
    najstarszy = TERAZ - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 30)
    for i in range(13):
        _podrob_zrzut(cfg, najstarszy + timedelta(days=i))

    usuniete = uslugi_backup.zastosuj_retencje(cfg, conn, kontekst=kontekst, teraz=TERAZ)

    assert usuniete
    assert uslugi_backup.usuniete_przez_retencje(conn, kontekst.command_id) == list(
        usuniete
    )
    inne_polecenie = Kontekst.nowy(
        entity_id=kontekst.entity_id, source="test", reason="inne polecenie"
    )
    assert uslugi_backup.usuniete_przez_retencje(conn, inne_polecenie.command_id) == []
