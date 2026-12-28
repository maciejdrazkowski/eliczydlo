"""Testy `uslugi.diagnostyka` — ODCZYT stanu systemu, dla
widoku „Centrum systemu > Diagnostyka"
.

Dwa tematy dostają szczególną uwagę, bo to one uzasadniają istnienie
tego modułu jako osobnej bramy:

1. **Sekrety.** `stan_sekretow` ma prawo dotknąć `core.sekrety`, ale
   `StanSekretow` jest ubogi Z ZAŁOŻENIA — testy sprawdzają, że pola z
   wartością sekretu (`cert_pem`, `klucz`, `token`) w ogóle nie istnieją
   na zwróconym obiekcie, nie tylko że są puste.
2. **Zero mutacji.** Diagnostyka, która przy okazji coś naprawia, jest
   gorsza niż jej brak. `test_stan_systemu_nie_mutuje_bazy` porównuje
   `conn.total_changes` przed i po — dowód, nie deklaracja."""

from __future__ import annotations

import dataclasses

import sqlite3
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from eliczydlo.core import db
from eliczydlo.__main__ import main
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import diagnostyka, harmonogram
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config


def _wygeneruj_p12(
    *, not_valid_after: datetime, not_valid_before: datetime | None = None, haslo: bytes | None = None
) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test KSeF")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_valid_before or datetime.now(UTC) - timedelta(days=1))
        .not_valid_after(not_valid_after)
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=(
            serialization.BestAvailableEncryption(haslo) if haslo else serialization.NoEncryption()
        ),
    )


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    sekrety_dir = tmp_path / "sekrety"
    # Katalog PODMIOTU — `cfg.sekrety_katalog` dokleja segment NIP-u.
    (sekrety_dir / NIP_TESTOWY).mkdir(parents=True)
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(sekrety_dir)},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://ksef-test.mf.gov.pl/api"}},
            },
        },
    )


@pytest.fixture
def conn(cfg: Konfiguracja):
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- stan_sekretow: ubogi z założenia ---------------------------------------


def test_stan_sekretow_brak_wszystkiego(cfg: Konfiguracja):
    stan = diagnostyka.stan_sekretow(cfg, "test")

    assert stan.certyfikat_obecny is False
    assert stan.certyfikat_srodowisko == "test"
    assert stan.certyfikat_wygasa_tekst == ""
    assert stan.certyfikat_dni_do_wygasniecia is None
    assert stan.haslo_p12_zaszyfrowane is None


def test_stan_sekretow_nie_niesie_pol_z_wartoscia_sekretu(cfg: Konfiguracja):
    """Kontrakt: „ŻADNEGO pola z wartością sekretu — to jest kontrakt,
    nie przeoczenie." Sprawdzone strukturalnie, nie tylko „jest puste"."""
    haslo_p12 = "HASLO-P12-TESTOWE-4471"
    haslo_jawne = "JAWNE-HASLO-P12-8830"
    dane_p12 = _wygeneruj_p12(
        not_valid_after=datetime.now(UTC) + timedelta(days=10), haslo=haslo_p12.encode("ascii")
    )
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(dane_p12)
    # Hasło do `ksef-test.p12` idzie pod `haslo_p12_test`; przynęta leży pod `haslo_p12_prod`, którego
    # to środowisko nie czyta, więc nie może wyjść w stanie.
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        f'[ksef]\nhaslo_p12_test = "{haslo_p12}"\nhaslo_p12_prod = "{haslo_jawne}"\n', encoding="utf-8"
    )
    klucz, _certyfikat, _dodatkowe = pkcs12.load_key_and_certificates(dane_p12, haslo_p12.encode("ascii"))
    pem_klucza = klucz.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")
    pierwsza_linia_klucza = pem_klucza.splitlines()[1]  # pierwsza linia treści Base64 klucza prywatnego

    stan = diagnostyka.stan_sekretow(cfg, "test")

    # Zamknięta lista: nowe pole to świadoma zmiana tej listy, a nie ciche dopisanie sekretu.
    dozwolone_pola = {
        "certyfikat_obecny",
        "certyfikat_srodowisko",
        "certyfikat_wygasa_tekst",
        "certyfikat_dni_do_wygasniecia",
        "haslo_p12_zaszyfrowane",
        "haslo_p12_format",
        "przeniesienie_z_ukladu",
        "niesprawdzono_w_procesie",
        "offline_wygasa_tekst",
    }
    assert set(stan.__dataclass_fields__) == dozwolone_pola
    nazwy_pol = {pole for pole in stan.__dataclass_fields__}
    assert "cert_pem" not in nazwy_pol
    assert "klucz" not in nazwy_pol
    assert "token" not in nazwy_pol
    # Wartości, nie tylko nazwy: hasło z `.p12`, hasło jawne z `secrets.toml` i treść klucza prywatnego.
    jawny_tekst = repr(stan)
    assert haslo_p12 not in jawny_tekst
    assert haslo_jawne not in jawny_tekst
    assert pierwsza_linia_klucza not in jawny_tekst
    assert "BEGIN" not in jawny_tekst


def test_stan_sekretow_liczy_dni_do_wygasniecia(cfg: Konfiguracja):
    za_45_dni = datetime.combine(date.today() + timedelta(days=45), time(12, 0), tzinfo=UTC)
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(
        _wygeneruj_p12(not_valid_after=za_45_dni)
    )

    stan = diagnostyka.stan_sekretow(cfg, "test")

    assert stan.certyfikat_obecny is True
    assert stan.certyfikat_dni_do_wygasniecia == 45
    assert stan.certyfikat_wygasa_tekst == za_45_dni.strftime("%Y-%m-%d")


def test_certyfikat_po_terminie_jest_uwaga_i_pisze_wygasl(cfg: Konfiguracja):
    """Certyfikat wygasł 30 dni temu (dni do wygaśnięcia = -30). Pozycja diagnostyki ma status "uwaga", a nie
    "ok", a szczegóły piszą "wygasł" z 30 dniami wstecz, nie "za -30 dni", i mówią, co zrobić."""
    wygasl = datetime.combine(date.today() - timedelta(days=30), time(12, 0), tzinfo=UTC)
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(
        _wygeneruj_p12(not_valid_after=wygasl, not_valid_before=wygasl - timedelta(days=365))
    )

    stan = diagnostyka.stan_sekretow(cfg, "test")
    pozycja = diagnostyka._policz_pozycja_certyfikat(stan, sprawdzono_tekst="dziś")

    assert stan.certyfikat_dni_do_wygasniecia == -30
    assert pozycja.status == "uwaga"
    assert pozycja.szczegoly == (
        f"Certyfikat KSeF (test) wygasł {wygasl.strftime('%Y-%m-%d')} (30 dni temu). "
        "Wysyłki i pobrania KSeF nie przejdą, dopóki nie będzie nowego certyfikatu: "
        "python -m eliczydlo ksef certyfikat-wniosek."
    )


def test_certyfikat_w_terminie_jest_ok_i_pisze_wygasa(cfg: Konfiguracja):
    """Certyfikat wygasa za 45 dni: pozycja "ok" i tekst "wygasa ... (za 45 dni)" jak dotychczas."""
    za_45_dni = datetime.combine(date.today() + timedelta(days=45), time(12, 0), tzinfo=UTC)
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(_wygeneruj_p12(not_valid_after=za_45_dni))

    stan = diagnostyka.stan_sekretow(cfg, "test")
    pozycja = diagnostyka._policz_pozycja_certyfikat(stan, sprawdzono_tekst="dziś")

    assert pozycja.status == "ok"
    assert pozycja.szczegoly == f"Certyfikat KSeF (test) wygasa {za_45_dni.strftime('%Y-%m-%d')} (za 45 dni)."


def test_stan_sekretow_haslo_dpapi_daje_true(cfg: Konfiguracja):
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_test_dpapi = "cokolwiek-zaszyfrowanego"\n', encoding="utf-8"
    )
    stan = diagnostyka.stan_sekretow(cfg, "test")
    assert stan.haslo_p12_zaszyfrowane is True


def test_stan_sekretow_haslo_jawne_daje_false(cfg: Konfiguracja):
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_test = "jawne-haslo"\n', encoding="utf-8"
    )
    stan = diagnostyka.stan_sekretow(cfg, "test")
    assert stan.haslo_p12_zaszyfrowane is False


# --- zdarzenia_od / nieudane_operacje / wersje_regul_zamknietych -----------


def _wstaw_zdarzenie(conn: sqlite3.Connection, ts: str, operacja: str = "cokolwiek") -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) VALUES (?, ?, 'test')",
        (ts, operacja),
    )
    conn.commit()


def test_zdarzenia_od_liczy_wylacznie_te_od_granicy(conn: sqlite3.Connection):
    _wstaw_zdarzenie(conn, "2026-08-27T09:00:00.000Z")
    _wstaw_zdarzenie(conn, "2026-08-27T10:00:00.000Z")
    _wstaw_zdarzenie(conn, "2026-08-26T23:00:00.000Z")  # przed granicą

    liczba = diagnostyka.zdarzenia_od(conn, od=datetime(2026, 8, 27, 0, 0, 0, tzinfo=UTC))
    assert liczba == 2


def test_zdarzenia_od_granica_w_innej_strefie_liczy_jak_utc(conn: sqlite3.Connection):
    """Granica 02:00 czasu polskiego (CEST) to 00:00 UTC: wynik jak wyżej,
    nie przesunięty o 2 h (czas lokalny bez strefy szedł
    do SQLite jak UTC)."""
    _wstaw_zdarzenie(conn, "2026-08-27T01:00:00.000Z")  # po granicy, przed 02:00 UTC
    _wstaw_zdarzenie(conn, "2026-08-26T23:00:00.000Z")  # przed granicą
    cest = timezone(timedelta(hours=2))

    assert diagnostyka.zdarzenia_od(conn, od=datetime(2026, 8, 27, 2, 0, tzinfo=cest)) == 1


def test_zdarzenia_od_odmawia_czasu_bez_strefy(conn: sqlite3.Connection):
    with pytest.raises(ValueError, match="strefę"):
        diagnostyka.zdarzenia_od(conn, od=datetime(2026, 8, 27))


def test_zdarzenia_od_pusty_dziennik_daje_zero(conn: sqlite3.Connection):
    assert diagnostyka.zdarzenia_od(conn, od=datetime(2026, 1, 1, tzinfo=UTC)) == 0


def test_nieudane_operacje_filtruje_tylko_sufiks(conn: sqlite3.Connection):
    _wstaw_zdarzenie(conn, "2026-08-27T09:00:00.000Z", "backup_zrzut")
    _wstaw_zdarzenie(conn, "2026-08-27T09:01:00.000Z", "backup_wyslij.nieudana")
    _wstaw_zdarzenie(conn, "2026-08-27T09:02:00.000Z", "ksef_pull_start.nieudana")

    wiersze = diagnostyka.nieudane_operacje(conn)
    operacje = {w["operacja"] for w in wiersze}
    assert operacje == {"backup_wyslij.nieudana", "ksef_pull_start.nieudana"}


def test_nieudana_operacja_zamyka_sie_udanym_biegiem_tej_samej_operacji_na_tym_samym_obiekcie(
    conn: sqlite3.Connection,
):
    """Sześć wpisów, w kolejności id. Zostają dwa: `faktura_zaksiegowanie.nieudana` (sukces dotyczy innej
    faktury, encja_id 6 zamiast 5) i `kpir.zaksieguj.nieudana` (sukces był PRZED porażką). Porażka
    `backup_wyslij.nieudana` znika po późniejszym `backup_wyslij` na tej samej encji `backup`."""
    wpisy = [
        ("backup_wyslij.nieudana", "backup", None),
        ("backup_wyslij", "backup", None),
        ("faktura_zaksiegowanie.nieudana", "faktura", 5),
        ("faktura_zaksiegowanie", "faktura", 6),
        ("kpir.zaksieguj", "kpir", None),
        ("kpir.zaksieguj.nieudana", "kpir", None),
    ]
    for operacja, encja, encja_id in wpisy:
        conn.execute(
            "INSERT INTO dziennik_zdarzen (ts, operacja, encja, encja_id) VALUES ('2026-08-27T09:00:00.000Z', ?, ?, ?)",
            (operacja, encja, encja_id),
        )
    conn.commit()

    otwarte = {w["operacja"] for w in diagnostyka.nieudane_operacje(conn)}
    assert otwarte == {"faktura_zaksiegowanie.nieudana", "kpir.zaksieguj.nieudana"}


def test_porazka_korekty_zakupu_zamyka_sie_sukcesem_toru_tylko_vat(conn: sqlite3.Connection):
    """Tor tylko VAT zapisuje sukces pod nazwą `ksiegowanie_faktury_zakupu_tylko_vat`, a porażka nosi nazwę wspólną.
    Sukces tego toru na tej samej fakturze zamyka porażkę, a sukces innej faktury jej nie zamyka. Przed poprawką
    mapa nie znała tej nazwy i porażka zostawała na liście także po udanym zaksięgowaniu."""
    def wpisz(operacja: str, encja_id: int) -> None:
        conn.execute(
            "INSERT INTO dziennik_zdarzen (ts, operacja, encja, encja_id) VALUES ('2026-08-27T09:00:00.000Z', ?, 'faktura_zakupu', ?)",
            (operacja, encja_id),
        )
        conn.commit()

    wpisz("ksiegowanie_faktury_zakupu.nieudana", 7)
    wpisz("ksiegowanie_faktury_zakupu_tylko_vat", 8)
    assert [w["operacja"] for w in diagnostyka.nieudane_operacje(conn)] == ["ksiegowanie_faktury_zakupu.nieudana"]

    wpisz("ksiegowanie_faktury_zakupu_tylko_vat", 7)
    assert diagnostyka.nieudane_operacje(conn) == ()


def test_porazka_ksiegowania_faktury_zamyka_sie_dokonczeniem_na_tym_samym_id(conn: sqlite3.Connection):
    """Porażki księgowania i dekretacji faktury zapisują encja_id. Udane dokończenie zapisuje się pod swoją nazwą,
    więc zamyka porażkę tej samej faktury. Trzecia porażka dekretacji (faktura 10) nie ma sukcesu i zostaje."""
    wpisy = [
        ("faktura_zaksiegowanie.nieudana", 5),
        ("faktura_korygujaca_zaksiegowanie.nieudana", 7),
        ("faktura_dekretacja.nieudana", 9),
        ("faktura_dekretacja.nieudana", 10),
        ("faktura_dokonczenie_ksiegowania", 5),
        ("faktura_korygujaca_zaksiegowana", 7),
        ("faktura_dokonczenie_dekretacji", 9),
    ]
    for operacja, encja_id in wpisy:
        conn.execute(
            "INSERT INTO dziennik_zdarzen (ts, operacja, encja, encja_id) "
            "VALUES ('2026-08-27T09:00:00.000Z', ?, 'faktura_sprzedazy', ?)",
            (operacja, encja_id),
        )
    conn.commit()

    otwarte = [(w["operacja"], w["encja_id"]) for w in diagnostyka.nieudane_operacje(conn)]
    assert otwarte == [("faktura_dekretacja.nieudana", 10)]


def test_wersje_regul_zamknietych_rozroznia_null(conn: sqlite3.Connection):
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, wersja_regul) VALUES "
        "('2026-01', 'abc123'), ('2026-02', NULL)"
    )
    conn.commit()

    pary = diagnostyka.wersje_regul_zamknietych(conn, 2026)

    assert pary == (("2026-01", "abc123"), ("2026-02", "nie zapisano"))


# --- stan_systemu: agregat + zero mutacji + izolacja awarii ----------------


def test_stan_systemu_nie_mutuje_bazy(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Dowód, nie deklaracja: funkcja diagnostyczna, która przy okazji coś
    zapisuje, jest gorsza niż jej brak."""
    przed = conn.total_changes
    diagnostyka.stan_systemu(cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False)
    assert conn.total_changes == przed


def test_stan_systemu_pozycje_w_ustalonej_kolejnosci(cfg: Konfiguracja, conn: sqlite3.Connection):
    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )
    assert [p.obszar for p in stan.pozycje] == [
        "Migracje",
        "Automat KSeF",
        "Certyfikat",
        "Reguły",
        "Dysk",
        "Zaległe pliki",
    ]
    for pozycja in stan.pozycje:
        assert pozycja.status in ("ok", "uwaga", "brak")


def test_stan_systemu_pusta_baza_pokazuje_braki_nie_ok(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Świeża baza, nic się jeszcze nie działo — stan pusty:
    nigdy „OK", gdy po prostu nie ma czego sprawdzić."""
    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )
    automat_pozycja = next(p for p in stan.pozycje if p.obszar == "Automat KSeF")
    certyfikat_pozycja = next(p for p in stan.pozycje if p.obszar == "Certyfikat")

    assert automat_pozycja.status == "brak"
    assert "NIGDY" in automat_pozycja.szczegoly
    assert certyfikat_pozycja.status == "brak"
    assert "Nie znaleziono certyfikatu" in certyfikat_pozycja.szczegoly
    assert stan.zdarzenia_24h == 0
    assert stan.nieudane_operacje == ()


def test_stan_systemu_zlicza_zdarzenia_i_formatuje_nieudane(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    teraz = datetime(2026, 8, 28, 12, 0, tzinfo=UTC)
    _wstaw_zdarzenie(conn, "2026-08-28T09:00:00.000Z", "backup_zrzut")
    _wstaw_zdarzenie(conn, "2026-08-28T09:01:00.000Z", "backup_wyslij.nieudana")
    _wstaw_zdarzenie(conn, "2026-08-01T09:00:00.000Z", "cos_dawnego")  # poza 24h

    stan = diagnostyka.stan_systemu(cfg, conn, teraz=teraz, pytaj_system=False)

    assert stan.zdarzenia_24h == 2
    assert len(stan.nieudane_operacje) == 1
    assert "backup_wyslij.nieudana" in stan.nieudane_operacje[0]


def test_stan_systemu_automat_z_wpisem_dziennika_bez_bledu_stref(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Regresja z dnia P: wpis `ksef_pull_koniec` ma znacznik
    UTC z `Z`, a wołający podawał `datetime.now` bez strefy, więc
    „Automat KSeF” kończył się „can't subtract offset-naive and
    offset-aware datetimes”."""
    _wstaw_zdarzenie(conn, "2026-08-28T07:00:00.000Z", "ksef_pull_koniec")

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.automat_blad == ""
    assert stan.automat.ostatni_udany_pull == datetime(2026, 8, 28, 7, 0, tzinfo=UTC)
    assert stan.automat.dni_bez_pobrania == 0


def test_stan_systemu_odmawia_czasu_bez_strefy(cfg: Konfiguracja, conn: sqlite3.Connection):
    with pytest.raises(ValueError, match="strefę"):
        diagnostyka.stan_systemu(cfg, conn, teraz=datetime(2026, 8, 28, 12, 0), pytaj_system=False)


def test_stan_systemu_izoluje_awarie_jednego_obszaru(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Kontrakt, dziewięć stanów, stan 5: awaria jednego obszaru nie gasi
    pozostałych."""

    def _wybuchnij(*args, **kwargs):
        raise RuntimeError("automat padł")

    monkeypatch.setattr(harmonogram, "stan_automatu", _wybuchnij)
    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(50))

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    automat_pozycja = next(p for p in stan.pozycje if p.obszar == "Automat KSeF")
    assert automat_pozycja.status == "brak"
    assert "Nie udało się sprawdzić" in automat_pozycja.szczegoly

    # Pozostałe obszary zostały policzone mimo awarii "Automat KSeF".
    migracje_pozycja = next(p for p in stan.pozycje if p.obszar == "Migracje")
    assert migracje_pozycja.status == "ok"
    dysk_pozycja = next(p for p in stan.pozycje if p.obszar == "Dysk")
    assert dysk_pozycja.status == "ok"


def _dysk_z_miejscem(wolne_gib: int):
    """Zastępuje `shutil.disk_usage`: dysk 100 GiB, z czego `wolne_gib` GiB wolnych."""
    gib = 1024**3
    return lambda _sciezka: SimpleNamespace(
        total=100 * gib, used=(100 - wolne_gib) * gib, free=wolne_gib * gib
    )


def test_dysk_uwaga_gdy_wolnego_miejsca_mniej_niz_jeden_gib(
    cfg: Konfiguracja, monkeypatch: pytest.MonkeyPatch
):
    """Brak pliku bazy, więc próg to 1 GiB = 1073741824 B. Zero wolnego
    miejsca daje 'uwaga' z tekstem o zwolnieniu miejsca; 50 GiB wolnego daje 'ok'."""
    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(0))
    pozycja = diagnostyka._policz_pozycja_dysk(cfg, sprawdzono_tekst="teraz")
    assert pozycja.status == "uwaga"
    assert "Zwolnij miejsce: zapis i kopia mogą się nie udać." in pozycja.szczegoly

    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(50))
    pozycja = diagnostyka._policz_pozycja_dysk(cfg, sprawdzono_tekst="teraz")
    assert pozycja.status == "ok"
    assert "Zwolnij miejsce" not in pozycja.szczegoly


def test_dysk_prog_rosnie_z_rozmiarem_bazy(cfg: Konfiguracja, monkeypatch: pytest.MonkeyPatch):
    """Baza 3 GiB (rzadki plik) daje próg 2 × 3 GiB = 6 GiB. Przy 2 GiB wolnych
    to 'uwaga', mimo że 2 GiB przekracza próg 1 GiB; przy 10 GiB wolnych to 'ok'."""
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("wb") as plik:
        plik.truncate(3 * 1024**3)

    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(2))
    pozycja = diagnostyka._policz_pozycja_dysk(cfg, sprawdzono_tekst="teraz")
    assert pozycja.status == "uwaga"

    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(10))
    pozycja = diagnostyka._policz_pozycja_dysk(cfg, sprawdzono_tekst="teraz")
    assert pozycja.status == "ok"


def test_stan_systemu_izoluje_awarie_pozycji_liczonej_przez_pozycja_bezpiecznie(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """`_pozycja_bezpiecznie` obsługuje "Migracje", "Reguły" i "Dysk" —
    osobna ścieżka kodu od "Automat KSeF"/"Certyfikat" (te mają własny
    try/except, bo ich wynik jest też wystawiony jako osobne pole
    `StanSystemu`). Ten test psuje `shutil.disk_usage`, więc gryzie
    wyłącznie na tej drugiej ścieżce."""

    def _wybuchnij(*args, **kwargs):
        raise OSError("dysk nieosiągalny")

    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _wybuchnij)

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    dysk_pozycja = next(p for p in stan.pozycje if p.obszar == "Dysk")
    assert dysk_pozycja.status == "brak"
    assert "Nie udało się sprawdzić" in dysk_pozycja.szczegoly

    # Reszta liczona jak zwykle mimo awarii "Dysk".
    migracje_pozycja = next(p for p in stan.pozycje if p.obszar == "Migracje")
    assert migracje_pozycja.status == "ok"
    reguly_pozycja = next(p for p in stan.pozycje if p.obszar == "Reguły")
    assert reguly_pozycja.status in ("ok", "uwaga")


def test_stan_systemu_automat_blad_niesie_powod_gdy_automat_pada(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """`stan.automat` samo w sobie NIE odróżnia „nigdy się nie pobrało" od
    „nie udało się sprawdzić" — po awarii to ten sam pusty wypełniacz
    (same `None`/`False`) co po świeżej instalacji, która faktycznie
    nigdy niczego nie pobrała. `automat_blad` jest jedynym miejscem, gdzie
    ta różnica przeżywa POZA `pozycje` — bez niego `centrum_diagnostyka
    .py` czytające `stan.automat.komunikat` wprost pokazałoby zmyśloną,
    ale gotowo brzmiącą diagnozę „zarejestruj zadanie"."""

    def _wybuchnij(*args, **kwargs):
        raise RuntimeError("automat padł")

    monkeypatch.setattr(harmonogram, "stan_automatu", _wybuchnij)

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.automat_blad == "automat padł"
    assert stan.automat.ostatni_udany_pull is None  # pusty wypełniacz, nie fakt


def test_stan_systemu_sekrety_blad_niesie_powod_gdy_sekrety_padaja(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Analogicznie do `automat_blad`: `stan.sekrety` po awarii
    `stan_sekretow` to `_sekrety_puste` — nieodróżnialne od
    prawdziwego „nic nie znaleziono" bez `sekrety_blad` osobno."""

    def _wybuchnij(*args, **kwargs):
        raise RuntimeError("sekrety padły")

    monkeypatch.setattr(diagnostyka, "stan_sekretow", _wybuchnij)

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.sekrety_blad == "sekrety padły"
    assert stan.sekrety.certyfikat_obecny is False  # pusty wypełniacz, nie fakt


def test_stan_systemu_bez_awarii_pola_bledow_puste(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Dowód od strony przeciwnej: w normalnym biegu (bez awarii) wszystkie
    cztery pola zostają puste, więc gałąź błędu w GUI nigdy nie odpala się
    bez powodu."""
    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )
    assert stan.automat_blad == ""
    assert stan.sekrety_blad == ""
    assert stan.zdarzenia_blad == ""
    assert stan.nieudane_operacje_blad == ""


def test_stan_systemu_izoluje_awarie_zdarzen_od(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """: `zdarzenia_od` czyta `dziennik_zdarzen` na tym samym `conn`
    co „Migracje" czyta `schema_migrations` — awaria tej samej klasy
    (jedna tabela, jedno zapytanie), więc izolowana tak samo. Dowód od
    strony właściciela: sześć kafli `pozycje` I `nieudane_operacje`
    (inne zapytanie, ta sama tabela) zostają policzone mimo awarii —
    ekran nie gaśnie w całości."""

    def _wybuchnij(*args, **kwargs):
        raise sqlite3.OperationalError("no such table: dziennik_zdarzen")

    monkeypatch.setattr(diagnostyka, "zdarzenia_od", _wybuchnij)
    monkeypatch.setattr(diagnostyka.shutil, "disk_usage", _dysk_z_miejscem(50))
    _wstaw_zdarzenie(conn, "2026-08-28T09:00:00.000Z", "backup_wyslij.nieudana")

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.zdarzenia_blad == "no such table: dziennik_zdarzen"
    assert stan.zdarzenia_24h == 0  # pusty wypełniacz, nie fakt „zero zdarzeń"

    # Właściciel, który otworzył ten ekran szukając awarii, wciąż widzi
    # wszystkie sześć kafli i listę incydentów — tylko licznik zdarzeń
    # doby milczy.
    assert [p.obszar for p in stan.pozycje] == [
        "Migracje",
        "Automat KSeF",
        "Certyfikat",
        "Reguły",
        "Dysk",
        "Zaległe pliki",
    ]
    migracje_pozycja = next(p for p in stan.pozycje if p.obszar == "Migracje")
    assert migracje_pozycja.status == "ok"
    dysk_pozycja = next(p for p in stan.pozycje if p.obszar == "Dysk")
    assert dysk_pozycja.status == "ok"
    assert stan.nieudane_operacje_blad == ""
    assert len(stan.nieudane_operacje) == 1


def test_stan_systemu_izoluje_awarie_nieudanych_operacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Lustrzane odbicie testu wyżej: `nieudane_operacje` pada, reszta
    (sześć kafli I `zdarzenia_24h`, inne zapytanie na tej samej tabeli)
    liczy się jak zwykle — obie awarie są niezależne, jedna nie ciągnie
    drugiej."""

    def _wybuchnij(*args, **kwargs):
        raise sqlite3.OperationalError("database disk image is malformed")

    monkeypatch.setattr(diagnostyka, "nieudane_operacje", _wybuchnij)
    _wstaw_zdarzenie(conn, "2026-08-28T09:00:00.000Z", "backup_zrzut")

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.nieudane_operacje_blad == "database disk image is malformed"
    assert stan.nieudane_operacje == ()  # pusty wypełniacz, nie fakt „brak incydentów"

    migracje_pozycja = next(p for p in stan.pozycje if p.obszar == "Migracje")
    assert migracje_pozycja.status == "ok"
    reguly_pozycja = next(p for p in stan.pozycje if p.obszar == "Reguły")
    assert reguly_pozycja.status in ("ok", "uwaga")
    assert stan.zdarzenia_blad == ""
    assert stan.zdarzenia_24h == 1


def _zapisz_certyfikat_za(cfg: Konfiguracja, dni: int) -> None:
    """Certyfikat KSeF środowiska test, którego termin wypada `dni` dni od dziś (ujemne: już po terminie)."""
    wygasa = datetime.combine(date.today() + timedelta(days=dni), time(12, 0), tzinfo=UTC)
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(
        _wygeneruj_p12(not_valid_after=wygasa, not_valid_before=wygasa - timedelta(days=365))
    )


def _pozycja_certyfikatu(cfg: Konfiguracja, conn: sqlite3.Connection) -> diagnostyka.PozycjaDiagnostyki:
    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )
    return next(p for p in stan.pozycje if p.obszar == "Certyfikat")


def test_certyfikat_po_terminie_jest_uwaga_z_data_wygasniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Wygasły 5 dni temu certyfikat nie może mieć statusu „ok”: wysyłki KSeF padają."""
    _zapisz_certyfikat_za(cfg, -5)

    pozycja = _pozycja_certyfikatu(cfg, conn)

    assert pozycja.status == "uwaga"
    assert "wygasł" in pozycja.szczegoly
    assert (date.today() - timedelta(days=5)).isoformat() in pozycja.szczegoly


@pytest.mark.parametrize(("dni", "status"), [(0, "uwaga"), (30, "uwaga"), (31, "ok")])
def test_certyfikat_ostrzega_od_progu_30_dni_wlacznie(
    cfg: Konfiguracja, conn: sqlite3.Connection, dni: int, status: str
):
    """Próg jak w skrzynce: termin za 30 dni już ostrzega, za 31 jeszcze nie."""
    _zapisz_certyfikat_za(cfg, dni)

    assert _pozycja_certyfikatu(cfg, conn).status == status


def _stan_certyfikatu(srodowisko: str, dni: int | None, *, niesprawdzono: bool = False) -> diagnostyka.StanSekretow:
    obecny = not niesprawdzono
    return diagnostyka.StanSekretow(
        certyfikat_obecny=obecny,
        certyfikat_srodowisko=srodowisko,
        certyfikat_wygasa_tekst="2026-09-01" if obecny else "",
        certyfikat_dni_do_wygasniecia=dni,
        haslo_p12_zaszyfrowane=True,
        haslo_p12_format=diagnostyka.FORMAT_HASLA_DPAPI,
        niesprawdzono_w_procesie=niesprawdzono,
    )


def test_certyfikat_test_po_terminie_wskazuje_polecenie_wniosku_programu():
    pozycja = diagnostyka._policz_pozycja_certyfikat(_stan_certyfikatu("test", -5), sprawdzono_tekst="x")

    assert pozycja.status == "uwaga"
    assert "python -m eliczydlo ksef certyfikat-wniosek" in pozycja.szczegoly


def test_certyfikat_prod_po_terminie_nie_wskazuje_polecenia_ktore_odmawia():
    """Program nie składa wniosku dla prod (`SRODOWISKA_WNIOSKU` to test i demo), więc polecenie
    `ksef certyfikat-wniosek` dla prod zawsze odmawia. Zdanie dla prod ma wskazać aplikację KSeF."""
    pozycja = diagnostyka._policz_pozycja_certyfikat(_stan_certyfikatu("prod", -5), sprawdzono_tekst="x")

    assert pozycja.status == "uwaga"
    assert "wygasł" in pozycja.szczegoly
    assert "certyfikat-wniosek" not in pozycja.szczegoly
    assert "w aplikacji KSeF" in pozycja.szczegoly
    assert "ksef-prod.p12" in pozycja.szczegoly


@pytest.mark.parametrize("dni", [0, 30])
def test_certyfikat_prod_przed_terminem_nie_wskazuje_polecenia_ktore_odmawia(dni: int):
    pozycja = diagnostyka._policz_pozycja_certyfikat(_stan_certyfikatu("prod", dni), sprawdzono_tekst="x")

    assert pozycja.status == "uwaga"
    assert "certyfikat-wniosek" not in pozycja.szczegoly
    assert "przed tym dniem" in pozycja.szczegoly
    assert "w aplikacji KSeF" in pozycja.szczegoly


def test_certyfikat_w_poswiadczeniach_systemd_mowi_tylko_to_co_wiadomo():
    """Certyfikat, którego ten proces nie widzi, nie jest dowodem, gdzie leży. Komunikat mówi, że nie
    sprawdzono w tym procesie, i nie twierdzi, że leży w poświadczeniach workera."""
    pozycja = diagnostyka._policz_pozycja_certyfikat(
        _stan_certyfikatu("prod", None, niesprawdzono=True), sprawdzono_tekst="x"
    )

    assert pozycja.status == "uwaga"
    assert "Nie sprawdzono w tym procesie" in pozycja.szczegoly
    assert "workera" not in pozycja.szczegoly
    assert "źródłem sekretów są poświadczenia systemd" in pozycja.szczegoly


def test_incydent_pokazuje_komunikat_bledu_z_dane_po_nie_powod(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Przyczyna awarii jest w `dane_po.komunikat`, a `reason` to tylko po co uruchomiono polecenie."""
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_po, reason) VALUES (?, ?, ?, ?, ?)",
        (
            "2026-08-28T01:00:00.000Z",
            "backup_wyslij.nieudana",
            "backup",
            '{"blad": "RuntimeError", "komunikat": "rclone: brak zdalnego gdrive"}',
            "nocna kopia",
        ),
    )
    conn.commit()

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.nieudane_operacje == (
        "2026-08-28T01:00:00.000Z backup_wyslij.nieudana (backup) — rclone: brak zdalnego gdrive",
    )


def test_incydent_bez_czytelnego_komunikatu_pokazuje_sama_operacje(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_po) VALUES (?, ?, ?, ?)",
        ("2026-08-28T01:00:00.000Z", "backup_wyslij.nieudana", "backup", "nie-json"),
    )
    conn.commit()

    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )

    assert stan.nieudane_operacje == ("2026-08-28T01:00:00.000Z backup_wyslij.nieudana (backup)",)


def _pozycja_obszaru(
    cfg: Konfiguracja, conn: sqlite3.Connection, obszar: str
) -> diagnostyka.PozycjaDiagnostyki:
    stan = diagnostyka.stan_systemu(
        cfg, conn, teraz=datetime(2026, 8, 28, 12, 0, tzinfo=UTC), pytaj_system=False
    )
    return next(p for p in stan.pozycje if p.obszar == obszar)


def test_migracje_bez_wpisu_w_schema_migrations_daja_uwaga_z_nazwa(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Baza bez wpisu o ostatniej migracji z katalogu: pozycja „Migracje” ma być „uwaga” i nazwać tę migrację."""
    zalegla = db.dostepne_migracje()[-1].stem
    conn.execute("DELETE FROM schema_migrations WHERE wersja = ?", (zalegla,))
    conn.commit()

    pozycja = _pozycja_obszaru(cfg, conn, "Migracje")

    assert pozycja.status == "uwaga"
    assert f"Zaległe migracje: 1 ({zalegla})" in pozycja.szczegoly


def test_migracje_w_komplecie_daja_ok_bez_zaleglych(cfg: Konfiguracja, conn: sqlite3.Connection):
    pozycja = _pozycja_obszaru(cfg, conn, "Migracje")

    assert pozycja.status == "ok"
    assert "Zaległe" not in pozycja.szczegoly


@pytest.mark.parametrize(
    ("koniec", "status"),
    [
        ("2026-08-27T07:00:00.000Z", "ok"),  # 1 dzień bez pobrania
        ("2026-08-25T07:00:00.000Z", "ok"),  # 3 dni: jeszcze w progu ciszy
        ("2026-08-24T07:00:00.000Z", "uwaga"),  # 4 dni: próg przekroczony
        ("2026-08-20T07:00:00.000Z", "uwaga"),  # 8 dni
    ],
)
def test_automat_ksef_uwaga_dopiero_po_progu_ciszy(
    cfg: Konfiguracja, conn: sqlite3.Connection, koniec: str, status: str
):
    """Próg ciszy pulla (`harmonogram.PROG_MILCZENIA_DNI`, 3 dni) rozstrzyga „ok” albo „uwaga”."""
    _wstaw_zdarzenie(conn, koniec, "ksef_pull_koniec")

    pozycja = _pozycja_obszaru(cfg, conn, "Automat KSeF")

    assert pozycja.status == status
    assert "Ostatnie udane pobranie z KSeF:" in pozycja.szczegoly


@pytest.mark.parametrize(
    ("pole", "wiersz", "wiersz_zdarzen"),
    [
        (
            "zdarzenia_blad",
            "Zdarzenia z ostatniej doby: nie udało się sprawdzić (database is locked).",
            None,
        ),
        # Odczyt zdarzeń się udał, więc zero w tym wierszu jest prawdziwe; błąd dotyczy tylko listy nieudanych operacji.
        (
            "nieudane_operacje_blad",
            "Nieudane operacje: nie udało się sprawdzić (database is locked).",
            "Zdarzenia z ostatniej doby: 0",
        ),
    ],
)
def test_cli_diagnostyka_stan_pokazuje_blad_odczytu_i_zwraca_1(
    tmp_path, capsys, monkeypatch, pole, wiersz, wiersz_zdarzen
):
    """Nieczytelny dziennik albo lista nieudanych operacji to błąd, nie zero: CLI pokazuje powód i kończy kodem 1.
    Każde z dwóch pól ma własną gałąź w `_polecenie_diagnostyka_stan`, więc test idzie po obu.
    Dla `zdarzenia_blad` zero w wierszu zdarzeń jest zakazane, bo odczyt się nie udał. Dla `nieudane_operacje_blad`
    odczyt zdarzeń się udał i wiersz pokazuje prawdziwe zero.
    Na starym kodzie CLI wypisuje „Zdarzenia z ostatniej doby: 0” albo nic o błędzie i kończy kodem 0."""
    plik = _zapisz_config(tmp_path)
    prawdziwy = diagnostyka.stan_systemu

    def z_bledem(cfg, conn, **kwargs):
        return dataclasses.replace(prawdziwy(cfg, conn, **kwargs), **{pole: "database is locked"})

    monkeypatch.setattr(diagnostyka, "stan_systemu", z_bledem)
    assert main(["--config", str(plik), "diagnostyka", "stan"]) == 1
    wyjscie = capsys.readouterr().out.splitlines()
    assert wiersz in wyjscie
    if wiersz_zdarzen is None:
        assert "Zdarzenia z ostatniej doby: 0" not in wyjscie
    else:
        assert wiersz_zdarzen in wyjscie
