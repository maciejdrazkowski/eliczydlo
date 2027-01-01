"""Zdania, które operacje przeniesienia pokazują przed potwierdzeniem i po wykonaniu.

Zdanie sprawdzenia ma cztery gałęzie: odmowa z budowy, niezgodny dowód, otwarte sprawy i zgodny wynik.
Sprawy pokazują się też przy niezgodnym dowodzie. Dane są fikcyjne, a funkcje wołane są przez rejestr operacji.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przeniesienie import operacje
from eliczydlo.przeniesienie.cel import OdmowaPrzeniesienia, RodzajOdpowiedzi, SprawaPrzeniesienia
from eliczydlo.przeniesienie.przelaczenie import WynikPrzelaczenia
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.zegar import Zegar

NAZWA_KOPII = "ksiegi-kopia-2026-12-15T10-00-00-000000Z.sqlite"
SPRAWA = SprawaPrzeniesienia(
    sprawa="karta:0123456789abcdef",
    kod="karta",
    opis="Która karta podatkowa obowiązuje od stycznia?",
    rodzaj=RodzajOdpowiedzi.WYBOR,
    wybory=("liniowy", "skala"),
)
ODMOWA = OdmowaPrzeniesienia(
    kod="przeniesienie.karta_podatkowa",
    zrodla=(),
    opis="Karta podatkowa nie ma odpowiednika w nowych księgach.",
    co_dalej="Zmień kartę w starym programie i uruchom sprawdzenie ponownie.",
)


def _raport(
    *,
    zgodny: bool = True,
    sprawy: tuple[SprawaPrzeniesienia, ...] = (),
    odmowy: tuple[OdmowaPrzeniesienia, ...] = (),
) -> Raport:
    return Raport(
        skrot="abc",
        zgodny=zgodny,
        pelny=True,
        brakujace_moduly=(),
        tabele=(),
        kontrole=(),
        sprawy=sprawy,
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
        odmowy=odmowy,
    )


def _zdanie_sprawdzenia(raport: Raport) -> str:
    wynik = operacje.SPRAWDZ.wynik
    assert isinstance(wynik, WynikKarta)
    return wynik.zdanie(raport)


def test_dowod_zgodny_bez_spraw_i_odmow() -> None:
    assert _zdanie_sprawdzenia(_raport()) == "Dowód zgodny, bez otwartych spraw."


def test_dowod_niezgodny_bez_spraw_i_odmow() -> None:
    assert _zdanie_sprawdzenia(_raport(zgodny=False)) == (
        "Dowód niezgodny z kopią. Nowe księgi się nie przełączą."
    )


def test_otwarte_sprawy_przy_zgodnym_dowodzie_pokazuja_opis_sprawy() -> None:
    zdanie = _zdanie_sprawdzenia(_raport(sprawy=(SPRAWA,)))

    assert zdanie == (
        "Otwarte sprawy: 1 (Która karta podatkowa obowiązuje od stycznia?). Rozstrzygnij je i sprawdź ponownie."
    )


def test_otwarte_sprawy_przy_niezgodnym_dowodzie_nie_znikaja() -> None:
    zdanie = _zdanie_sprawdzenia(_raport(zgodny=False, sprawy=(SPRAWA,)))

    assert zdanie.startswith("Dowód niezgodny z kopią. Nowe księgi się nie przełączą.")
    assert "Otwarte sprawy: 1 (Która karta podatkowa obowiązuje od stycznia?)." in zdanie


def test_odmowa_z_budowy_pokazuje_swoj_komunikat_i_co_dalej() -> None:
    # Budowa ustawia `zgodny` na False także przy odmowie, więc odmowa musi przebić zdanie o niezgodnym dowodzie.
    zdanie = _zdanie_sprawdzenia(_raport(zgodny=False, odmowy=(ODMOWA,)))

    assert zdanie == f"{ODMOWA.opis} {ODMOWA.co_dalej}"
    assert "Dowód niezgodny" not in zdanie


def test_odmowa_z_budowy_pokazuje_pierwsza_odmowe_i_sprawy() -> None:
    druga = OdmowaPrzeniesienia(kod="przeniesienie.inna", zrodla=(), opis="Druga odmowa.", co_dalej="Nie pokazuj.")

    zdanie = _zdanie_sprawdzenia(_raport(zgodny=False, sprawy=(SPRAWA,), odmowy=(ODMOWA, druga)))

    assert zdanie.startswith(f"{ODMOWA.opis} {ODMOWA.co_dalej}")
    assert "Druga odmowa" not in zdanie
    assert "Otwarte sprawy: 1 (Która karta podatkowa obowiązuje od stycznia?)." in zdanie


def test_powtorzone_przelaczenie_nie_twierdzi_o_przerwaniu() -> None:
    wynik = operacje.WYKONAJ.wynik
    assert isinstance(wynik, WynikKarta)

    zdanie = wynik.zdanie(WynikPrzelaczenia(stan_firmy=cast(Any, None), powtorzone=True, ostrzezenia=()))

    assert zdanie == "Firma jest w nowych księgach po tym przełączeniu."
    assert "Przerwane" not in zdanie


def test_pierwsze_przelaczenie_mowi_o_przelaczeniu() -> None:
    wynik = operacje.WYKONAJ.wynik
    assert isinstance(wynik, WynikKarta)

    zdanie = wynik.zdanie(WynikPrzelaczenia(stan_firmy=cast(Any, None), powtorzone=False, ostrzezenia=()))

    assert zdanie == "Firma przełączona na nowe księgi."


def _firma(katalog: Path) -> Path:
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "config.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    kopie = katalog / "kopie-ksiag"
    kopie.mkdir()
    conn = otworz(kopie / NAZWA_KOPII)
    try:
        migruj(conn, teraz=datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
    finally:
        conn.close()
    return katalog


def _kontekst(katalog: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC)),
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
    )


def _skutki_podgladu(katalog: Path) -> tuple[str, ...]:
    potwierdzenie_operacji = operacje.ODTWORZ_KOPIE.potwierdzenie
    assert potwierdzenie_operacji is not None
    podglad = potwierdzenie_operacji.podglad(_kontekst(katalog), operacje.OdtworzKopie(kopia=NAZWA_KOPII))
    return podglad.skutki


def test_podglad_bez_nowej_bazy_nie_mowi_o_odsunieciu(tmp_path: Path) -> None:
    firma = _firma(tmp_path)

    assert _skutki_podgladu(firma) == (f"Nowa baza eliczydlo.ksiegi.sqlite powstanie z kopii {NAZWA_KOPII}.",)


def test_podglad_z_uszkodzona_nowa_baza_mowi_o_odsunieciu(tmp_path: Path) -> None:
    firma = _firma(tmp_path)
    (firma / "eliczydlo.ksiegi.sqlite").write_bytes(b"uszkodzona baza " * 400)

    skutki = _skutki_podgladu(firma)

    assert len(skutki) == 2
    assert "odsunięta" in skutki[1]

