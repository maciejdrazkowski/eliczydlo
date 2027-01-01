"""`[sekrety] zrodlo`: DPAPI (laptop) albo poświadczenia systemd (serwer).

Testy mierzą od strony
odbiorcy: to, co dostaje `ksef.auth`/`jpk.bramka` (`wczytaj_certyfikat_ksef`,
`) i ekran Diagnostyki (`stan_sekretow`), a nie same
ścieżki.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import KonfiguracjaError, SekretyError
from eliczydlo.core import sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import diagnostyka
from tests.stare_fikstury import NIP_TESTOWY, NIP_TESTOWY_SPOLKA

HASLO = b"tajne-haslo-p12"


def _p12(haslo: bytes | None) -> bytes:
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=30))
        .sign(klucz, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=klucz,
        cert=cert,
        cas=None,
        encryption_algorithm=(
            serialization.BestAvailableEncryption(haslo) if haslo else serialization.NoEncryption()
        ),
    )


def _cfg(tmp_path: Path, sekcja_sekretow: dict[str, str], nip: str = NIP_TESTOWY) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": nip, "nazwa": "Testowa"},
            "sekrety": sekcja_sekretow,
            "ksef": {"srodowisko_domyslne": "prod"},
        },
    )


@pytest.fixture
def poswiadczenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Katalog udający `$CREDENTIALS_DIRECTORY` usługi systemd."""
    katalog = tmp_path / "credentials"
    katalog.mkdir()
    monkeypatch.setenv(sekrety.ZMIENNA_KATALOGU_POSWIADCZEN, str(katalog))
    return katalog


# --- reguła 5: brak klucza to odmowa --------------------------------------


def test_brak_klucza_zrodlo_to_odmowa_a_nie_domyslne_dpapi(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, {"katalog": str(tmp_path / "sekrety")})
    with pytest.raises(KonfiguracjaError, match=r"\[sekrety\] zrodlo"):
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")


def test_nieznane_zrodlo_to_odmowa(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, {"katalog": str(tmp_path), "zrodlo": "keyring"})
    with pytest.raises(KonfiguracjaError, match="keyring"):
        sekrety.sciezka_sekretu(cfg, "secrets.toml")


def test_systemd_bez_zmiennej_katalogu_to_odmowa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(sekrety.ZMIENNA_KATALOGU_POSWIADCZEN, raising=False)
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})
    with pytest.raises(SekretyError, match="CREDENTIALS_DIRECTORY"):
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")


# --- systemd-credentials: odczyt ------------------------------------------


def test_systemd_czyta_p12_i_haslo_z_poswiadczen_z_nipem(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    """Serwerowy config NIE ma `[sekrety] katalog` — źródło systemd nie może
    go dotykać (inaczej `KeyError` zamiast certyfikatu)."""
    (poswiadczenia / f"{NIP_TESTOWY}.ksef-prod.p12").write_bytes(_p12(HASLO))
    (poswiadczenia / f"{NIP_TESTOWY}.haslo_p12_prod").write_bytes(HASLO)
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})

    cert = sekrety.wczytaj_certyfikat_ksef(cfg, "prod")

    assert cert is not None
    assert cert.cert_pem.startswith("-----BEGIN CERTIFICATE-----")
    assert cert.ostrzezenie_bezpieczenstwa is None


def test_systemd_nie_czyta_poswiadczen_innego_podmiotu(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    (poswiadczenia / f"{NIP_TESTOWY}.ksef-prod.p12").write_bytes(_p12(None))
    spolka = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD}, nip=NIP_TESTOWY_SPOLKA)

    assert sekrety.wczytaj_certyfikat_ksef(spolka, "prod") is None
    assert sekrety.sciezka_sekretu(spolka, "ksef-prod.p12").name == (
        f"{NIP_TESTOWY_SPOLKA}.ksef-prod.p12"
    )


def test_systemd_haslo_z_nowa_linia_to_odmowa_a_nie_obciecie(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    (poswiadczenia / f"{NIP_TESTOWY}.ksef-prod.p12").write_bytes(_p12(HASLO))
    (poswiadczenia / f"{NIP_TESTOWY}.haslo_p12_prod").write_bytes(HASLO + b"\n")
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})

    with pytest.raises(SekretyError, match="nowej linii") as blad:
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")
    assert HASLO.decode() not in str(blad.value)


def test_systemd_zaszyfruj_haslo_odmawia_i_podaje_systemd_creds(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})
    with pytest.raises(SekretyError, match="systemd-creds encrypt") as blad:
        sekrety.zaszyfruj_haslo_p12(cfg, "prod", "cokolwiek")
    assert f"{NIP_TESTOWY}.haslo_p12_prod" in str(blad.value)
    assert "cokolwiek" not in str(blad.value)


# --- diagnostyka: format, nigdy wartość -----------------------------------


def test_diagnostyka_systemd_raportuje_format_bez_wartosci(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    (poswiadczenia / f"{NIP_TESTOWY}.ksef-prod.p12").write_bytes(_p12(HASLO))
    (poswiadczenia / f"{NIP_TESTOWY}.haslo_p12_prod").write_bytes(HASLO)
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})

    stan = diagnostyka.stan_sekretow(cfg, "prod")

    assert stan.certyfikat_obecny is True
    assert stan.haslo_p12_format == diagnostyka.FORMAT_HASLA_SYSTEMD
    assert stan.haslo_p12_zaszyfrowane is True
    assert HASLO.decode() not in repr(stan)


def test_systemd_bez_certyfikatu_w_procesie_to_nie_sprawdzono_nie_nie_znaleziono(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    """Web na serwerze nie dostaje `.p12` (jednostka web nie ma LoadCredentialEncrypted na certyfikat).
    Brak pliku w tym procesie to brak dostępu, więc diagnostyka nie może mówić „nie znaleziono”."""
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})

    stan = diagnostyka.stan_sekretow(cfg, "prod")
    pozycja = diagnostyka._policz_pozycja_certyfikat(stan, sprawdzono_tekst="teraz")

    assert stan.certyfikat_obecny is False
    assert stan.niesprawdzono_w_procesie is True
    assert pozycja.status == "uwaga"
    assert "Nie sprawdzono w tym procesie" in pozycja.szczegoly
    assert "nie znaleziono" not in pozycja.szczegoly.lower()


def test_dpapi_bez_certyfikatu_to_nadal_nie_znaleziono(tmp_path: Path) -> None:
    """Przy `dpapi` ten sam proces czyta sekrety, więc brak pliku to prawdziwy brak certyfikatu."""
    cfg = _cfg(tmp_path, {"katalog": str(tmp_path / "sekrety"), "zrodlo": sekrety.ZRODLO_DPAPI})

    stan = diagnostyka.stan_sekretow(cfg, "prod")
    pozycja = diagnostyka._policz_pozycja_certyfikat(stan, sprawdzono_tekst="teraz")

    assert stan.niesprawdzono_w_procesie is False
    assert pozycja.status == "brak"
    assert "Nie znaleziono certyfikatu KSeF" in pozycja.szczegoly


def test_diagnostyka_systemd_bez_hasla_to_pusty_format(
    tmp_path: Path, poswiadczenia: Path
) -> None:
    cfg = _cfg(tmp_path, {"zrodlo": sekrety.ZRODLO_SYSTEMD})

    stan = diagnostyka.stan_sekretow(cfg, "prod")

    assert stan.haslo_p12_format == ""
    assert stan.haslo_p12_zaszyfrowane is None


@pytest.mark.parametrize(
    ("wpis", "format_oczekiwany", "zaszyfrowane"),
    [
        ('haslo_p12_prod_dpapi = "AAAA"', diagnostyka.FORMAT_HASLA_DPAPI, True),
        ('haslo_p12_prod = "jawne-haslo"', diagnostyka.FORMAT_HASLA_JAWNY, False),
    ],
)
def test_diagnostyka_dpapi_raportuje_format_bez_wartosci(
    tmp_path: Path, wpis: str, format_oczekiwany: str, zaszyfrowane: bool
) -> None:
    cfg = _cfg(tmp_path, {"katalog": str(tmp_path / "sekrety"), "zrodlo": sekrety.ZRODLO_DPAPI})
    cfg.sekrety_katalog.mkdir(parents=True)
    (cfg.sekrety_katalog / "secrets.toml").write_text(f"[ksef]\n{wpis}\n", encoding="utf-8")

    stan = diagnostyka.stan_sekretow(cfg, "prod")

    assert stan.haslo_p12_format == format_oczekiwany
    assert stan.haslo_p12_zaszyfrowane is zaszyfrowane
    assert "jawne-haslo" not in repr(stan)


def test_cli_zaszyfruj_przy_systemd_odmawia_przed_pytaniem_o_haslo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import getpass

    from eliczydlo.__main__ import main

    def nie_pytaj(*_a: object, **_k: object) -> str:
        raise AssertionError("CLI zapytało o hasło mimo źródła systemd")

    monkeypatch.setattr(getpass, "getpass", nie_pytaj)
    plik = tmp_path / "config.toml"
    plik.write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\n\n'
        f'[sekrety]\nzrodlo = "{sekrety.ZRODLO_SYSTEMD}"\n',
        encoding="utf-8",
    )

    kod = main(["--config", str(plik), "sekrety", "zaszyfruj-haslo-p12", "--srodowisko", "prod"])

    assert kod == 1
    assert "systemd-creds encrypt" in capsys.readouterr().out
