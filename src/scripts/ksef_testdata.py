"""Dane testowe środowiska testowego KSeF: podmioty i faktury do pobrania,
żeby test na żywym `api-test.ksef.mf.gov.pl` nie wymagał ręcznego
przygotowania.

Działa WYŁĄCZNIE na środowisku testowym i odmawia na każdym innym, także
gdy środowisko w configu nazywa się `test`, a adres wskazuje host
produkcyjny albo przedprodukcyjny. Narzędzie deweloperskie, nie część
pakietu `eliczydlo`.

Przebieg:
1. `POST /testdata/person` dla nabywcy (NIP z `--nabywca-nip`, domyślnie
   `[firma] nip`): osoba w kontekście tego NIP-u z uprawnieniem
   właścicielskim (scenariusz JDG z dokumentacji MF).
2. To samo dla fikcyjnego sprzedawcy: losowy NIP i PESEL z poprawną sumą
   kontrolną.
3. Faktura FA(3) od sprzedawcy do nabywcy produkcyjnym łańcuchem
   `ksef.auth.uwierzytelnij` (self-signed, jak na środowisku testowym)
   i `ksef.wyslij.wyslij_fakture`; numer KSeF wraca na wyjście.

Kontrakt ze specyfikacji KSeF API TE w wersji v2 (CIRFMF/ksef-api:
`open-api.json`, `dane-testowe-scenariusze.md`, `api-changelog.md`):
- `/testdata/person`: `nip`, `pesel`, `isBailiff`, `description` (5-256
  znaków); odpowiedź 400 z `exceptionCode` 30001 „Podmiot lub uprawnienie
  już istnieje" oznacza, że przy powtórnym uruchomieniu to sukces;
- endpointu tworzącego faktury nie ma, dlatego faktura idzie łańcuchem
  wysyłki;
- operacje testdata nie wymagają tokenu Bearer.

Osoby utworzone przez `person` mają uprawnienie Owner, które wystarcza do
wysłania i pobrania faktury na `api-test.ksef.mf.gov.pl`. Osobnego
nadawania uprawnień (`POST /testdata/permissions`) skrypt nie robi: przy
specyfikacji w wersji v2 KSeF odpowiada tam 503, gdy `authorizedIdentifier`
jest tym samym NIP-em, którym uwierzytelnia się program (`SubjectIdentifier`
typu Nip).

Uruchomienie z katalogu `src`:
`python scripts/ksef_testdata.py [--nabywca-nip NIP] [--liczba-faktur N]`
"""

from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core.xsd import WalidatorXSD  # noqa: E402
from eliczydlo.ksef import auth, wyslij  # noqa: E402
from eliczydlo.bledy import KsefError  # noqa: E402

SRODOWISKO = "test"
#: Hosty, na których danych testowych nie ma: produkcyjny i przedprodukcyjny.
HOSTY_ZAKAZANE = frozenset({"api.ksef.mf.gov.pl", "api-demo.ksef.mf.gov.pl"})
#: „Podmiot lub uprawnienie już istnieje" (tabela błędów 400 w OpenAPI).
KOD_JUZ_ISTNIEJE = 30001
SZABLON_FA3 = Path(__file__).parent / "_fa3_szablon_seed.xml"

_NIP_WAGI = (6, 5, 7, 2, 3, 4, 5, 6, 7)
_PESEL_WAGI = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)


class TestdataError(RuntimeError):
    """Dane testowe nie zostały przygotowane: złe środowisko albo KSeF
    odpowiedział inaczej, niż mówi specyfikacja."""


@dataclass(frozen=True)
class FakturaTestowa:
    numer: str
    nr_ksef: str
    sprzedawca_nip: str
    nabywca_nip: str


def odmow_gdy_nie_test(srodowisko: str, base_url: str) -> None:
    if srodowisko != SRODOWISKO:
        raise TestdataError(
            f"Dane testowe KSeF zakłada się tylko na środowisku {SRODOWISKO!r}, "
            f"nie na {srodowisko!r}."
        )
    host = urlparse(base_url).hostname or ""
    if host in HOSTY_ZAKAZANE:
        raise TestdataError(
            f"Adres {base_url} wskazuje host {host}, na którym nie ma danych "
            "testowych; wprowadzanie ich jest dozwolone wyłącznie na środowisku "
            "testowym."
        )


def losowy_nip(rng: random.Random) -> str:
    """NIP fikcyjny z poprawną sumą kontrolną (wagi 6,5,7,2,3,4,5,6,7 mod 11) i zgodny
    z TNrNIP ze schematu FA(3): cyfry 2 i 3 nie mogą być obie zerem. Reszta 10 nie ma cyfry
    kontrolnej, więc takie losowanie się powtarza zamiast wpisywać 0, który nie jest sumą."""
    while True:
        baza = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(8)]
        kontrolna = sum(w * c for w, c in zip(_NIP_WAGI, baza, strict=True)) % 11
        if kontrolna == 10 or (baza[1] == 0 and baza[2] == 0):
            continue
        return "".join(map(str, baza)) + str(kontrolna)


def losowy_pesel(rng: random.Random) -> str:
    """PESEL fikcyjny z poprawną sumą kontrolną (wagi 1,3,7,9,1,3,7,9,1,3
    mod 10); data urodzenia i numer porządkowy losowe."""
    data = f"{rng.randint(60, 99):02d}{rng.randint(1, 12):02d}{rng.randint(1, 28):02d}"
    dziesiec_cyfr = data + f"{rng.randint(0, 9999):04d}"
    suma = sum(w * int(c) for w, c in zip(_PESEL_WAGI, dziesiec_cyfr, strict=True))
    return dziesiec_cyfr + str((10 - suma % 10) % 10)


def _kody_wyjatkow(r: httpx.Response) -> list[int]:
    """Kody z odpowiedzi błędu KSeF (`exception.exceptionDetailList`)."""
    try:
        dane = r.json()
    except ValueError:
        return []
    if not isinstance(dane, dict):
        return []
    lista = (dane.get("exception") or {}).get("exceptionDetailList") or []
    kody: list[int] = []
    for wpis in lista:
        if isinstance(wpis, dict) and isinstance(wpis.get("exceptionCode"), int):
            kody.append(wpis["exceptionCode"])
    return kody


def zaloz_osobe(http: httpx.Client, base_url: str, nip: str, pesel: str, opis: str) -> bool:
    """`True`, gdy KSeF utworzył osobę; `False`, gdy już istniała (30001)."""
    r = http.post(
        f"{base_url}/testdata/person",
        json={"nip": nip, "pesel": pesel, "isBailiff": False, "description": opis},
    )
    if r.status_code == 200:
        return True
    if r.status_code == 400 and KOD_JUZ_ISTNIEJE in _kody_wyjatkow(r):
        return False
    raise TestdataError(
        f"Zakładanie osoby w kontekście NIP {nip}: KSeF odpowiada HTTP "
        f"{r.status_code}: {r.text[:500]}"
    )


def wystaw_fakture_testowa(
    cfg: core_config.Konfiguracja,
    http: httpx.Client,
    base_url: str,
    *,
    sprzedawca_nip: str,
    nabywca_nip: str,
    numer: str,
    teraz: datetime,
) -> str:
    """Jedna faktura FA(3) od fikcyjnego sprzedawcy do nabywcy, tą samą
    drogą co program. Zwraca numer KSeF."""
    sesja = auth.uwierzytelnij(cfg, srodowisko=SRODOWISKO, client=http, nip=sprzedawca_nip)
    faktura_xml = SZABLON_FA3.read_text(encoding="utf-8").format(
        nip_sprzedawcy=sprzedawca_nip,
        nip_nabywcy=nabywca_nip,
        numer_faktury=numer,
        data_wytworzenia=teraz.strftime("%Y-%m-%dT%H:%M:%SZ"),
        data_wystawienia=teraz.strftime("%Y-%m-%d"),
    ).encode("utf-8")
    wynik_xsd = WalidatorXSD(cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd").waliduj(faktura_xml)
    if not wynik_xsd.ok:
        raise TestdataError(f"Faktura {numer} nie przechodzi walidacji XSD: {wynik_xsd.bledy[:3]}")
    wynik = wyslij.wyslij_fakture(
        base_url, sesja, faktura_xml, client=http, przed_wyslaniem=lambda session_ref: None
    )
    if not wynik.przyjeta or not wynik.nr_ksef:
        raise TestdataError(
            f"KSeF nie nadał numeru fakturze {numer}: status {wynik.status_kod} "
            f"{wynik.status_opis}; {wynik.powod_odrzucenia or ''}"
        )
    return wynik.nr_ksef


def przygotuj(
    cfg: core_config.Konfiguracja,
    http: httpx.Client,
    *,
    nabywca_nip: str | None = None,
    liczba_faktur: int = 1,
    rng: random.Random | None = None,
    teraz: datetime | None = None,
) -> list[FakturaTestowa]:
    """Zakłada osoby nabywcy i fikcyjnego sprzedawcy na środowisku
    testowym, potem wystawia `liczba_faktur` faktur od sprzedawcy do
    nabywcy."""
    base_url = cfg.ksef_base_url(SRODOWISKO)
    odmow_gdy_nie_test(SRODOWISKO, base_url)
    nabywca_nip = nabywca_nip or cfg.firma_nip
    rng = rng or random.SystemRandom()
    teraz = teraz or datetime.now(timezone.utc)
    sprzedawca_nip = losowy_nip(rng)

    zaloz_osobe(http, base_url, nabywca_nip, losowy_pesel(rng), f"Dane testowe: nabywca {nabywca_nip}")
    zaloz_osobe(
        http, base_url, sprzedawca_nip, losowy_pesel(rng), f"Dane testowe: sprzedawca {sprzedawca_nip}"
    )

    faktury: list[FakturaTestowa] = []
    for i in range(liczba_faktur):
        numer = f"FV/TESTDATA-{teraz.strftime('%Y%m%d%H%M%S')}-{i + 1}"
        nr_ksef = wystaw_fakture_testowa(
            cfg,
            http,
            base_url,
            sprzedawca_nip=sprzedawca_nip,
            nabywca_nip=nabywca_nip,
            numer=numer,
            teraz=teraz,
        )
        faktury.append(
            FakturaTestowa(
                numer=numer,
                nr_ksef=nr_ksef,
                sprzedawca_nip=sprzedawca_nip,
                nabywca_nip=nabywca_nip,
            )
        )
    return faktury


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Dane testowe KSeF (tylko środowisko testowe): podmioty i faktury."
    )
    parser.add_argument(
        "--nabywca-nip", help="NIP nabywcy faktur; domyślnie [firma] nip z config.toml"
    )
    parser.add_argument("--liczba-faktur", type=int, default=1)
    args = parser.parse_args(argv)
    if args.liczba_faktur < 1:
        parser.error("--liczba-faktur musi być co najmniej 1")

    cfg = core_config.wczytaj()
    try:
        with httpx.Client(timeout=30.0) as http:
            faktury = przygotuj(
                cfg, http, nabywca_nip=args.nabywca_nip, liczba_faktur=args.liczba_faktur
            )
    except (TestdataError, KsefError, httpx.HTTPError) as blad:
        print(f"BLAD: {type(blad).__name__}: {blad}", file=sys.stderr)
        return 2

    for f in faktury:
        print(
            f"nr_ksef={f.nr_ksef} numer_faktury={f.numer} "
            f"sprzedawca_nip={f.sprzedawca_nip} nabywca_nip={f.nabywca_nip}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
