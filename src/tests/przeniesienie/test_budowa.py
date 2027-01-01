"""Budowa nowej bazy: tabele niegotowych modułów, odmowa i przeniesienie częściowe.

Stara baza jest mała, a ładowanie to atrapa, która kopiuje tylko tabele `kontrahent` i `podmiot`.
Wartości oczekiwane są wpisane ręcznie, nie liczone kodem.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, gotowosc, zrodlo
from eliczydlo.przeniesienie.budowa import zbuduj
from eliczydlo.przeniesienie.cel import OdmowaPrzeniesienia, RodzajOdpowiedzi, SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.liczenie import KontrolaLiczenia
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar

WZORZEC = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
kontrahent|dekret_id|INTEGER
lista_plac|id|INTEGER
lista_plac|kwota|TEXT
podmiot|id|INTEGER
podmiot|entity_id|TEXT
podmiot|nazwa|TEXT
podmiot|utworzono_ts|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

LOS = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
lista_plac|scala|lista_plac_nowa|place|test
podmiot|zostaje|podmiot|rdzen|test
"""

OPIS_RDZEN = """[[tabela]]
stara = "kontrahent"
nowe = ["kontrahent_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa FROM kontrahent_nowy"

[tabela.kolumny]
id = "CALKOWITA"
nazwa = "TEKST"
dekret_id = "KLUCZ_NIEGOTOWY"

[tabela.nieodtworzone]
dekret_id = "moduł z dekretami nie jest jeszcze gotowy"

[[tabela]]
stara = "podmiot"
nowe = ["podmiot"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa, utworzono_ts FROM podmiot"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
nazwa = "TEKST"
utworzono_ts = "CHWILA"
"""

CONFIG = """[firma]
forma_prawna = "JDG"
"""
# NIP firmy w starej bazie. Jest to `entity_id` podmiotu.
NIP_PODMIOTU = "1122003017"

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))

FIRMA_JDG_KPIR = Firma(
    id="F02",
    nazwa="Firma Próbna",
    okresy=(OkresCech(Okno(date(2026, 1, 1), None), Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)),),
)
# Gotowe tylko rdzen i pcc, więc reszta modułów wymaganych przez cechy firmy ma być na liście braków.
GOTOWE_RDZEN_PCC = tuple(gotowosc.Gotowosc(m, Gdy()) for m in ("rdzen", "pcc"))
BRAKI_JDG_KPIR = ("bank", "faktury", "kpir", "ordynacja", "pit", "vat", "zus")
# Prawdziwa funkcja, zanim fixture `swiat` ją podmieni. Testy bez cech z góry wołają ją same.
_PRAWDZIWA_FIRMA_NOWEJ = budowa._firma_nowej


def _zaladuj_rdzen(
    z: zrodlo.Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Atrapa ładowania: przenosi kontrahentów i podmiot modułu rdzen, bez wyborów i odmów.
    if "rdzen" in moduly:
        conn.execute("CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, nazwa TEXT, utworzono_ts TEXT)")
        conn.execute(
            "CREATE TABLE przeniesienie_id "
            "(stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)"
        )
        for wiersz in z.wiersze("kontrahent"):
            conn.execute("INSERT INTO kontrahent_nowy (id, nazwa) VALUES (?, ?)", (wiersz["id"], wiersz["nazwa"]))
            conn.execute(
                "INSERT INTO przeniesienie_id VALUES ('kontrahent', ?, 'kontrahent_nowy', ?)",
                (str(wiersz["id"]), wiersz["id"]),
            )
        for wiersz in z.wiersze("podmiot"):
            conn.execute(
                "INSERT INTO podmiot (id, nazwa, utworzono_ts) VALUES (?, ?, ?)",
                (wiersz["id"], wiersz["nazwa"], wiersz["utworzono_ts"]),
            )
            conn.execute(
                "INSERT INTO przeniesienie_id VALUES ('podmiot', ?, 'podmiot', ?)",
                (str(wiersz["id"]), wiersz["id"]),
            )
    return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS_RDZEN, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_rdzen)
    # Migrator ma własny test, a tu tabele nowej bazy tworzy atrapa ładowania.
    monkeypatch.setattr(budowa.baza, "migruj", lambda conn, *, teraz: ())
    # Atrapa nie zakłada podmiotu, więc cechy firmy są z góry ustalone, a każdy moduł jest gotowy.
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: FIRMA_JDG_KPIR)
    monkeypatch.setattr(
        gotowosc, "GOTOWE", tuple(gotowosc.Gotowosc(m, Gdy()) for _, moduly in gotowosc.WYMAGANIA for m in moduly)
    )
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _stara(katalog: Path, kontrahent: list[tuple[object, ...]], lista: list[tuple[object, ...]]) -> Path:
    plik = katalog / "stara.db"
    conn = sqlite3.connect(plik)
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, dekret_id INTEGER)")
        conn.execute("CREATE TABLE lista_plac (id INTEGER PRIMARY KEY, kwota TEXT)")
        # Prawdziwa stara baza zawsze ma jeden wiersz podmiotu, a `entity_id` to NIP firmy, jak w migracji 0016.
        conn.execute(
            "CREATE TABLE podmiot (id INTEGER PRIMARY KEY CHECK (id = 1), entity_id TEXT NOT NULL UNIQUE, "
            "nazwa TEXT NOT NULL, utworzono_ts TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) "
            "VALUES (1, ?, 'Firma Próbna', '2026-01-01T00:00:00.000Z')",
            (NIP_PODMIOTU,),
        )
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)])
        conn.executemany("INSERT INTO kontrahent (id, nazwa, dekret_id) VALUES (?, ?, ?)", kontrahent)
        conn.executemany("INSERT INTO lista_plac (id, kwota) VALUES (?, ?)", lista)
        conn.commit()
    finally:
        conn.close()
    return plik


def _zbuduj(katalog: Path, moduly: tuple[str, ...], *, czesciowo: bool) -> Raport:
    return zbuduj(
        katalog / "stara.db",
        katalog / "config.toml",
        katalog / "nowa.db",
        moduly,
        (),
        ZEGAR,
        czesciowo=czesciowo,
    )


def test_pusta_tabela_niegotowego_modulu_przechodzi_i_jest_w_pominiete(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pominiete == ("lista_plac",)
    assert raport.zgodny is True
    assert raport.pelny is True
    assert raport.brakujace_moduly == ()


def test_jeden_wiersz_niegotowego_modulu_przy_czesciowo_false_daje_modul_niegotowy(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[(1, "100.00")])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert info.value.kod == "przeniesienie.modul_niegotowy"
    assert "lista_plac" in info.value.komunikat
    assert "place" in info.value.komunikat
    # Odmowa przychodzi przed zapisem, więc nie zostaje plik nowej bazy.
    assert not (swiat / "nowa.db").exists()


def test_jeden_wiersz_niegotowego_modulu_przy_czesciowo_true_daje_pelny_false(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[(1, "100.00")])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.pelny is False
    assert raport.brakujace_moduly == ("place",)
    assert raport.pominiete == ("lista_plac",)
    assert len(raport.ostrzezenia) == 1


def test_niepusty_klucz_niegotowy_przy_czesciowo_false_daje_modul_niegotowy(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", 7)], lista=[])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert info.value.kod == "przeniesienie.modul_niegotowy"
    assert "kontrahent.dekret_id" in info.value.komunikat
    assert "liczba wierszy 1" in info.value.komunikat


def test_niepusty_klucz_niegotowy_przy_czesciowo_true_daje_pelny_false(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", 7)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.pelny is False
    assert raport.pominiete == ("lista_plac",)
    assert any("kontrahent.dekret_id" in o for o in raport.ostrzezenia)


def test_pusty_klucz_niegotowy_przechodzi_i_firma_jest_pelna(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pelny is True
    assert raport.ostrzezenia == ()


OPIS_KONTRAHENCI = """[[tabela]]
stara = "kontrahenci_cache"
nowe = ["kontrahent", "kontrahent_sprawdzenie"]
klucz = ["nip"]
odtworzenie = "SELECT nip FROM kontrahent"

[tabela.kolumny]
nip = "TEKST"
status_vat = "KLUCZ_NIEGOTOWY"
"""


def _plan_kontrahentow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, czesciowo: bool) -> budowa._Plan:
    los = tmp_path / "los_tabel.tsv"
    los.write_text(
        LOS + "kontrahenci_cache|scala|kontrahent,kontrahent_sprawdzenie|bank|dane i ostatni status\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    plik = tmp_path / "kontrahenci.toml"
    plik.write_text(OPIS_KONTRAHENCI, encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE TABLE kontrahenci_cache (nip TEXT, nazwa TEXT, adres TEXT, data_zapisu TEXT, "
            "status_vat TEXT, entity_id TEXT)"
        )
        conn.execute("INSERT INTO kontrahenci_cache (nip, status_vat) VALUES ('1122003017', 'ZATW')")
        return budowa._plan(
            zrodlo.Zrodlo(polaczenie=conn, konfiguracja={}),
            ("kontrahenci_cache",),
            ("rdzen",),
            (wczytaj(plik),),
            czesciowo=czesciowo,
        )
    finally:
        conn.close()


def test_kontrahenci_cache_z_statusem_odmawia_z_liczba_wierszy_i_modulem_bank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(Odmowa) as blad:
        _plan_kontrahentow(tmp_path, monkeypatch, czesciowo=False)

    assert blad.value.kod == "przeniesienie.modul_niegotowy"
    assert "kontrahenci_cache.status_vat" in blad.value.komunikat
    assert "liczba wierszy 1" in blad.value.komunikat
    assert "modułu bank" in blad.value.komunikat


def test_kontrahenci_cache_z_statusem_przy_czesciowo_ostrzega_z_liczba_wierszy_i_modulem_bank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan_kontrahentow(tmp_path, monkeypatch, czesciowo=True)

    assert plan.pelny is False
    assert len(plan.ostrzezenia) == 1
    assert "kontrahenci_cache.status_vat" in plan.ostrzezenia[0]
    assert "liczba wierszy 1" in plan.ostrzezenia[0]
    assert "modułu bank" in plan.ostrzezenia[0]


def test_istniejaca_nowa_baza_to_blad_programu(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    (swiat / "nowa.db").write_bytes(b"")

    with pytest.raises(ValueError, match="już istnieje"):
        _zbuduj(swiat, ("rdzen",), czesciowo=False)


def test_prog_reguly_zakupu_z_losem_znika_jest_w_pominiete(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    (swiat / "config.toml").write_text(CONFIG + "\n[kpir]\nprog_reguly_zakupu = 3\n", encoding="utf-8")

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pominiete == ("lista_plac", "kpir.prog_reguly_zakupu")


SKROT_NAZWY = ("kontrahent", "dziennik_zdarzen", "kopia_zapasowa", "kolejka_zadan", "ksef_stan_pobierania")
ZDARZENIOWE = ("dziennik_zdarzen", "kopia_zapasowa", "kolejka_zadan", "ksef_stan_pobierania")


def _skrot_bazy(plik: Path, kontrahent: str, zdarzenia: tuple[str, ...]) -> str:
    conn = sqlite3.connect(plik)
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, ?)", (kontrahent,))
        for tabela in ZDARZENIOWE:
            conn.execute(f"CREATE TABLE {tabela} (id INTEGER PRIMARY KEY, opis TEXT)")
            conn.executemany(f"INSERT INTO {tabela} (opis) VALUES (?)", [(z,) for z in zdarzenia])
        conn.commit()
        return budowa._skrot(zrodlo.Zrodlo(polaczenie=conn, konfiguracja={}), SKROT_NAZWY, ())
    finally:
        conn.close()


def test_skrot_pomija_dziennik_kopie_kolejke_i_stan_ksef(tmp_path: Path) -> None:
    """Wpisy w dzienniku, kopiach, kolejce i stanie KSeF nie zmieniają skrótu, a zmiana kontrahenta już tak."""
    bez_zdarzen = _skrot_bazy(tmp_path / "a.db", "Anna", ())
    ze_zdarzeniami = _skrot_bazy(tmp_path / "b.db", "Anna", ("wpis", "wpis"))
    inny_kontrahent = _skrot_bazy(tmp_path / "c.db", "Beata", ())

    assert ze_zdarzeniami == bez_zdarzen
    assert inny_kontrahent != bez_zdarzen


def _skrot_konfiguracji(konfiguracja: dict[str, object]) -> str:
    conn = sqlite3.connect(":memory:")
    try:
        return budowa._skrot(zrodlo.Zrodlo(polaczenie=conn, konfiguracja=konfiguracja), (), ())
    finally:
        conn.close()


def _konfiguracja(baza: str, katalog_sekretow: str, forma: str) -> dict[str, object]:
    return {
        "firma": {"forma_prawna": forma},
        "sciezki": {"baza_danych": baza},
        "sekrety": {"katalog": katalog_sekretow},
    }


def test_skrot_nie_zmienia_sie_gdy_zmieni_sie_sciezka_na_komputerze() -> None:
    przed = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "JDG"))
    po = _skrot_konfiguracji(_konfiguracja("D:/dane/eliczydlo.db", "C:/sekrety", "JDG"))

    assert po == przed


def test_skrot_zmienia_sie_gdy_zmieni_sie_klucz_firmowy() -> None:
    przed = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "JDG"))
    po = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "SPOLKA"))

    assert po != przed


def test_raport_nie_zmienia_skrotu_gdy_inna_sciezka_bazy_na_komputerze(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    drugi_config = swiat / "config-drugi.toml"
    drugi_config.write_text(CONFIG + '\n[sciezki]\nbaza_danych = "inne/eliczydlo.db"\n', encoding="utf-8")

    pierwszy = zbuduj(
        swiat / "stara.db", swiat / "config.toml", swiat / "nowa-1.db", ("rdzen",), (), ZEGAR, czesciowo=False
    )
    drugi = zbuduj(swiat / "stara.db", drugi_config, swiat / "nowa-2.db", ("rdzen",), (), ZEGAR, czesciowo=False)

    assert drugi.skrot == pierwszy.skrot


def test_odmowa_bez_losu_ma_liste_modulow_przed_soba(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Lista niegotowych modułów idzie pierwsza, a odmowa bez losu za nią, w jednej odmowie. Przed zapisem.
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    plan_oryginalny = budowa._plan
    bez_losu = Odmowa(
        kod="przeniesienie.kolumna_bez_losu",
        komunikat="Tabela x nie ma właściciela w pliku losów.",
        co_dalej="Dopisz los.",
    )
    monkeypatch.setattr(
        budowa, "_plan", lambda *a, **k: replace(plan_oryginalny(*a, **k), bez_losu=bez_losu)
    )
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert info.value.kod == "przeniesienie.kolumna_bez_losu"
    assert info.value.komunikat.startswith("Niegotowe moduły: ")
    assert "faktury" in info.value.komunikat
    assert info.value.komunikat.endswith("Tabela x nie ma właściciela w pliku losów.")
    assert not (swiat / "nowa.db").exists()


def test_moduly_cech_firmy_ida_do_brakow_i_daja_pelny_false(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.brakujace_moduly == BRAKI_JDG_KPIR
    assert raport.pelny is False


def test_moduly_cech_firmy_przy_czesciowo_false_daja_odmowe_z_pelna_lista_i_bez_bazy(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert info.value.kod == "przeniesienie.modul_niegotowy"
    assert info.value.komunikat == "Niegotowe moduły: " + ", ".join(BRAKI_JDG_KPIR) + "."
    assert not (swiat / "nowa.db").exists()


def _opis_z_kontrola_kwot(nowy: str) -> str:
    return OPIS_RDZEN + (
        "\n[[kontrola]]\n"
        'nazwa = "kwoty kontrahentów"\n'
        'kolumny = ["kontrahent.id"]\n'
        'stary = "SELECT SUM(id) * 100 FROM kontrahent"\n'
        f'nowy = "{nowy}"\n'
    )


@pytest.mark.parametrize(
    ("nowy", "zgodny"),
    [
        pytest.param("SELECT SUM(id) * 100 FROM kontrahent_nowy", True, id="jednakowe-sumy"),
        pytest.param("SELECT (SUM(id) + 5) * 100 FROM kontrahent_nowy", False, id="zamienione-kwoty"),
    ],
)
def test_niezgodna_suma_kontrolna_odbiera_zgodnosc_i_pokazuje_ostrzezenie(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, nowy: str, zgodny: bool
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    (swiat / "opisy" / "rdzen.toml").write_text(_opis_z_kontrola_kwot(nowy), encoding="utf-8")
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.zgodny is zgodny
    niezgodne = [o for o in raport.ostrzezenia if o.startswith("Suma kwoty kontrahentów")]
    assert niezgodne == ([] if zgodny else ["Suma kwoty kontrahentów nie zgadza się: przed 1.00, po 6.00."])


def _zaladuj_bez_podmiotu(
    sprawy: tuple[SprawaPrzeniesienia, ...] = (), odmowy: tuple[OdmowaPrzeniesienia, ...] = ()
) -> Callable[..., WynikLadowania]:
    # Prawdziwy `rdzen` nie wstawia podmiotu, gdy brakuje daty albo NIP. Nowa baza ma tylko pustą tabelę podmiot.
    def zaladuj(
        _z: zrodlo.Zrodlo, conn: sqlite3.Connection, _moduly: tuple[str, ...], _wybory: object, _zegar: Zegar
    ) -> WynikLadowania:
        conn.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, nazwa TEXT, utworzono_ts TEXT)")
        # Odtworzenie z opisu czyta `kontrahent_nowy`, więc nowa baza ma ją jak po prawdziwym ładowaniu.
        conn.execute("CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute(
            "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)"
        )
        for wiersz in _z.wiersze("kontrahent"):
            conn.execute("INSERT INTO kontrahent_nowy (id, nazwa) VALUES (?, ?)", (wiersz["id"], wiersz["nazwa"]))
            conn.execute(
                "INSERT INTO przeniesienie_id VALUES ('kontrahent', ?, 'kontrahent_nowy', ?)",
                (str(wiersz["id"]), wiersz["id"]),
            )
        return WynikLadowania(sprawy=sprawy, odmowy=odmowy, przyjete=(), ostrzezenia=(), nieuzyte_wybory=())

    return zaladuj


def _nie_wolana(_kontekst: object) -> tuple[()]:
    raise AssertionError("Bez firmy kontrola liczenia nie może być wołana.")


def test_brak_daty_rozpoczecia_daje_raport_ze_sprawa_zamiast_bledu_firmy(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    monkeypatch.setattr(budowa, "_kontrole_modulu", lambda _modul: (KontrolaLiczenia(pole="pit", funkcja=_nie_wolana),))
    sprawa = SprawaPrzeniesienia(
        sprawa="rdzen.podmiot_data_rozpoczecia:0",
        kod="rdzen.podmiot_data_rozpoczecia",
        opis="Od kiedy firma prowadzi działalność?",
        rodzaj=RodzajOdpowiedzi.DATA,
        wybory=(),
    )
    monkeypatch.setattr(budowa, "_firma_nowej", _PRAWDZIWA_FIRMA_NOWEJ)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_bez_podmiotu(sprawy=(sprawa,)))
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.sprawy == (sprawa,)
    assert raport.zmiany == ()
    assert raport.pelny is False
    assert raport.brakujace_moduly == ("bank", "faktury", "ordynacja", "vat")


def test_odmowa_podmiotu_bez_nip_daje_raport_z_odmowa_zamiast_bledu_firmy(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    odmowa = OdmowaPrzeniesienia(
        kod="rdzen.podmiot_bez_nip",
        zrodla=(),
        opis="Config nie podaje NIP firmy, a podmiot bez NIP nie powstaje.",
        co_dalej="Dopisz firma.nip do config.toml i uruchom przeniesienie od nowa.",
    )
    monkeypatch.setattr(budowa, "_firma_nowej", _PRAWDZIWA_FIRMA_NOWEJ)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_bez_podmiotu(odmowy=(odmowa,)))
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert [o.kod for o in raport.odmowy] == ["rdzen.podmiot_bez_nip"]
    assert raport.sprawy == ()
    assert raport.zgodny is False
    assert raport.brakujace_moduly == ("bank", "faktury", "ordynacja", "vat")


def _brak_nazwy(_nowa: Path) -> Firma:
    # Tak odczyt firmy odpowiada, gdy w nowej bazie jest podmiot, a nie ma wpisu `firma.nazwa`.
    raise Odmowa("firma.brak_nazwy", "Firma nie ma nazwy.", "Wpisz nazwę firmy w ustawieniach.")


def test_odpowiedz_na_date_bez_nazwy_daje_raport_z_otwarta_sprawa_nazwy(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    monkeypatch.setattr(budowa, "_kontrole_modulu", lambda _modul: (KontrolaLiczenia(pole="pit", funkcja=_nie_wolana),))
    monkeypatch.setattr(budowa, "_firma_nowej", _brak_nazwy)
    sprawa = SprawaPrzeniesienia(
        sprawa="rdzen.firma_nazwa_od:0",
        kod="rdzen.firma_nazwa_od",
        opis="Od kiedy obowiązuje nazwa firmy?",
        rodzaj=RodzajOdpowiedzi.DATA,
        wybory=(),
    )
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_bez_podmiotu(sprawy=(sprawa,)))
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.sprawy == (sprawa,)
    assert raport.odmowy == ()
    assert raport.zmiany == ()
    assert raport.pelny is False


def test_brak_nazwy_bez_sprawy_zostaje_bledem_firmy(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    monkeypatch.setattr(budowa, "_firma_nowej", _brak_nazwy)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_bez_podmiotu())
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    with pytest.raises(Odmowa) as blad:
        _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert blad.value.kod == "firma.brak_nazwy"


def test_firma_zmieniona_w_trakcie_wymaga_modulow_obu_okresow(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    dwa_okresy = Firma(
        id="F09",
        nazwa="Firma Pr\u00f3bna",
        okresy=(
            OkresCech(
                Okno(date(2026, 1, 1), date(2026, 6, 30)),
                Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY),
            ),
            OkresCech(
                Okno(date(2026, 7, 1), None),
                Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY),
            ),
        ),
    )
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: dwa_okresy)
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.brakujace_moduly == ("bank", "faktury", "kpir", "ordynacja", "pit", "ryczalt", "vat", "zus")


def test_otwarta_sprawa_daje_pelny_false_bo_firma_nie_ma_jeszcze_okresow(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    sprawa = SprawaPrzeniesienia(
        sprawa="rdzen.forma_prawna_od:0",
        kod="rdzen.forma_prawna_od",
        opis="Od kiedy obowi\u0105zuje forma prawna firmy?",
        rodzaj=RodzajOdpowiedzi.DATA,
        wybory=(),
    )

    def z_sprawa(z: zrodlo.Zrodlo, conn: sqlite3.Connection, moduly: tuple[str, ...], wybory: object, zegar: Zegar):
        wynik = _zaladuj_rdzen(z, conn, moduly, (), zegar)
        return WynikLadowania(sprawy=(sprawa,), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=wynik.nieuzyte_wybory)

    monkeypatch.setattr(budowa, "zaladuj", z_sprawa)
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.pelny is False
    assert raport.sprawy == (sprawa,)


def test_firma_bez_okresow_w_budowie_daje_brak_modulow_stalych_zamiast_pustej_listy(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Okresy czyta si\u0119 z tabel modu\u0142\u00f3w w budowie. Gdy ich nie ma, pusta lista by ukry\u0142a modu\u0142y sta\u0142e.
    monkeypatch.setattr(gotowosc, "GOTOWE", GOTOWE_RDZEN_PCC)
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: Firma(id="F08", nazwa="Firma Pr\u00f3bna", okresy=()))
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.brakujace_moduly == ("bank", "faktury", "ordynacja", "vat")
    assert raport.pelny is False
