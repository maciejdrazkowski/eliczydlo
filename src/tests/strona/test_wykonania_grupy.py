"""Lista wykonań jednej grupy i przekierowanie po wysłaniu wielu dokumentów.

Lista czyta bazę otwartej firmy w katalogu tymczasowym, więc pokazuje tylko wykonania tej firmy. Przekierowanie
sprawdza sama funkcja wysyłki z atrapą usługi, bo prawdziwa operacja z polem liczbowym wiele leży w innym module testów.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko as srodowisko_modul
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, ZlecenieGrupy
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza.wykonanie import wiersze_grupy, wstaw, zapisz_koniec
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
CSRF = "token-grupy"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.STRONA)
GRUPA = "a" * 32
INNA_GRUPA = "b" * 32
ID_PIERWSZY = "1" * 32
ID_DRUGI = "2" * 32
ID_OBCY = "3" * 32
BRAK_GRUPY = "c" * 32
OPERACJA = "test.wyslij_grupe"

FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


def _wykonanie(id_polecenia: str, stan: StanWykonania) -> Wykonanie[object]:
    return Wykonanie(id_polecenia=id_polecenia, operacja=OPERACJA, stan=stan, wynik=None, odmowa=None, powtorka=False)


def _klient(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    # Prawdziwa sesja i baza w katalogu tymczasowym; podmieniona jest tylko tożsamość, dostęp i rama strony
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    baza = baza_firmy(config)
    conn = otworz(baza)
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    monkeypatch.setattr(srodowisko_modul, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko_modul.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: ())
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: ())
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: ())
    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=config, baza=baza, tylko_odczyt=True, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k: Rama())
    sr = Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: SimpleNamespace(),
        nowe_id=lambda: ID_PIERWSZY,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )
    app = FastAPI()
    app.state.ustawienia = ust
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app, follow_redirects=False), baza


def _wstaw_wykonania(baza: Path) -> None:
    conn = otworz(baza)
    try:
        for id_polecenia, grupa, stan in (
            (ID_PIERWSZY, GRUPA, "wykonane"),
            (ID_DRUGI, GRUPA, "odmowa"),
            (ID_OBCY, INNA_GRUPA, "wykonane"),
        ):
            wstaw(
                conn,
                id_polecenia=id_polecenia,
                id_grupy=grupa,
                operacja=OPERACJA,
                wejscie="STRONA",
                osoba="Test",
                dane_json="{}",
                skrot_danych="skrot-grupy",
                podglad_json=None,
                skrot_podgladu=None,
                stan="zlecone",
                teraz=CHWILA,
            )
            if stan == "odmowa":
                zapisz_koniec(conn, id_polecenia, "odmowa", None, '{"kod": "test.odmowa"}', CHWILA)
            else:
                zapisz_koniec(conn, id_polecenia, stan, None, None, CHWILA)
        conn.commit()
    finally:
        conn.close()


def test_lista_grupy_pokazuje_tylko_wykonania_tej_grupy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    klient, baza = _klient(tmp_path, monkeypatch)
    _wstaw_wykonania(baza)
    odpowiedz = klient.get(f"/wykonania?grupa={GRUPA}")
    assert odpowiedz.status_code == 200
    tekst = odpowiedz.text
    assert f"/wykonania/{ID_PIERWSZY}" in tekst
    assert f"/wykonania/{ID_DRUGI}" in tekst
    assert f"/wykonania/{ID_OBCY}" not in tekst
    assert "Wykonane" in tekst and "Odmowa" in tekst


@pytest.mark.parametrize("zapytanie", [f"grupa={BRAK_GRUPY}", "grupa=zla-grupa", ""])
def test_grupa_bez_wykonan_mowi_jasno_zamiast_pustej_tabeli(
    zapytanie: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    klient, baza = _klient(tmp_path, monkeypatch)
    _wstaw_wykonania(baza)
    odpowiedz = klient.get(f"/wykonania?{zapytanie}")
    assert odpowiedz.status_code == 200
    assert "nie ma wykonań tej grupy" in odpowiedz.text
    assert f"/wykonania/{ID_PIERWSZY}" not in odpowiedz.text


def test_wiersze_grupy_ida_w_kolejnosci_zlecenia_a_nie_wedlug_skrotu(tmp_path: Path) -> None:
    # Cała grupa ma jeden czas zlecenia, a id_polecenia to skrót, więc kolejność daje tylko id wiersza.
    # Identyfikatory są malejące alfabetycznie względem wstawiania, żeby sortowanie po nich dało inny wynik.
    conn = otworz(tmp_path / "eliczydlo.db")
    try:
        migruj(conn, teraz=CHWILA)
        for id_polecenia in ("f" * 32, "e" * 32, "d" * 32):
            wstaw(
                conn,
                id_polecenia=id_polecenia,
                id_grupy=GRUPA,
                operacja=OPERACJA,
                wejscie="STRONA",
                osoba="Test",
                dane_json="{}",
                skrot_danych="skrot-grupy",
                podglad_json=None,
                skrot_podgladu=None,
                stan="zlecone",
                teraz=CHWILA,
            )
        conn.commit()
        wiersze = wiersze_grupy(conn, GRUPA)
    finally:
        conn.close()
    assert [id_polecenia for id_polecenia, _, _ in wiersze] == ["f" * 32, "e" * 32, "d" * 32]


def test_wysylka_wielu_dokumentow_wraca_na_liste_grupy(monkeypatch: pytest.MonkeyPatch) -> None:
    # Odmowa usługi nie wchodzi w tę ścieżkę: wszystkie wykonania dostają stan wykonane, a przekierowanie idzie na grupę
    monkeypatch.setattr(operacje, "_dokumenty", lambda op, numery: ())
    monkeypatch.setattr(operacje, "_wysylka_z_potwierdzeniem", lambda op: True)
    wywolania: list[ZlecenieGrupy[object]] = []

    def zlec_wiele(sr: object, zlecenie: ZlecenieGrupy[object]) -> tuple[Wykonanie[object], ...]:
        wywolania.append(zlecenie)
        return (_wykonanie(ID_PIERWSZY, StanWykonania.WYKONANE), _wykonanie(ID_DRUGI, StanWykonania.WYKONANE))

    monkeypatch.setattr(operacje, "zlec_wiele", zlec_wiele)
    form = FormData([("wybrane", "1"), ("wybrane", "2"), ("skrot_podgladu", "skrot-grupy")])
    odpowiedz = operacje._wykonaj_wiele_strona(
        SimpleNamespace(sr=None),
        SimpleNamespace(klucz=OPERACJA),
        form,
        GRUPA,
        Path("config.toml"),
        WYKONAWCA,
    )
    assert len(wywolania) == 1
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/wykonania?grupa={GRUPA}"
