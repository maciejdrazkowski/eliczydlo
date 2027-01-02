"""Ekran Nowe księgi po starcie: wynik zlecenia, przerwane zlecenie, zgoda, przełączenie i aktualizacja bazy.

Dane są fikcyjne. Operacje `wykonaj` i `przygotuj` podmieniają się w module ekranu, a zapis zlecenia, kody wyjścia,
straż sesji, pliki stanu i szablony działają naprawdę. Pliki stanu powstają w katalogu tymczasowym.
"""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.okno.wybor import NAZWA_WYNIKU_KSIEG, NAZWA_ZLECENIA_KSIEG
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.wykonanie import Przygotowane, Wykonanie, Zlecenie
from eliczydlo.przeniesienie.dowod import DowodTabeli, Suma
from eliczydlo.przeniesienie.operacje import ZATWIERDZ
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.przeniesienie.zlecenie import ZlecenieKsiag
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import aplikacja, nowe_ksiegi, nowe_ksiegi_przelaczenie as przelaczenie
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

# Poprawna suma kontrolna NIP-u, bo rejestr firm przyjmuje tylko takie numery
NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-przelaczenie"
CSRF = "csrf-przelaczenie"
NAGLOWEK_ZRODLA = {"Origin": ADRES}
ID = "b" * 32
ADRES_EKRAN = f"/firmy/{NIP}/nowe-ksiegi"
ADRES_ZATWIERDZ = f"/firmy/{NIP}/nowe-ksiegi/zatwierdz"
ADRES_COFNIJ = f"/firmy/{NIP}/nowe-ksiegi/cofnij"
ADRES_AKTUALIZUJ = f"/firmy/{NIP}/nowe-ksiegi/aktualizuj"
ADRES_DALEJ = f"/firmy/{NIP}/nowe-ksiegi/dalej"
ADRES_RAPORT = f"/firmy/{NIP}/nowe-ksiegi/raport"
ADRES_SPRAWDZ = f"/firmy/{NIP}/nowe-ksiegi/sprawdz"
SKROT_RAPORTU = "raport-fikcyjny"
SKROT_PODGLADU = "podglad-fikcyjny"
KOPERTA_WYKONANA: dict[str, object] = {
    "wersja": 1,
    "stan": "wykonane",
    "id_polecenia": ID,
    "wynik": {"stan_firmy": "NOWA", "powtorzone": False, "ostrzezenia": []},
    "odmowa": [],
    "podglad": None,
    "skrot": None,
    "pliki": [],
    "uwagi": [],
    "czynnosc": "wykonaj",
}


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    stan = katalog / "stan"
    stan.mkdir()
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=stan,
        zegar=Zegar(),
    )


def _firma(ust: UstawieniaStrony, katalog: Path) -> Path:
    config = (katalog / "firma" / "config.toml").resolve()
    config.parent.mkdir(parents=True)
    config.write_text(
        f'[firma]\nnip = "{NIP}"\nnazwa = "Firma Testowa"\n\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8"
    )
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma Testowa", config=config))
    return config


def _klient(ust: UstawieniaStrony, zakonczenia: list[int]) -> TestClient:
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    przelaczenie.podlacz_przelaczenie(app, ust, zakonczenia.append)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _stan(ust: UstawieniaStrony) -> Path:
    assert ust.stan is not None
    return ust.stan


def _podglad(skrot_podgladu: str) -> Przygotowane[object]:
    podglad = SimpleNamespace(skrot_raportu=SKROT_RAPORTU, skutki=("Firma przejdzie do nowych ksiąg.",))
    return Przygotowane(podglad=podglad, skrot=skrot_podgladu, przepisz="")


def _podglad_cofniecia(skrot_podgladu: str) -> Przygotowane[object]:
    podglad = SimpleNamespace(wpisy=(), skutki=("Firma wraca do starego programu.",))
    return Przygotowane(podglad=podglad, skrot=skrot_podgladu, przepisz="")


def _wynik_pliku(stan: Path, dane: dict[str, object]) -> None:
    (stan / NAZWA_WYNIKU_KSIEG).write_text(json.dumps(dane), encoding="utf-8")


def _zlecenie_odczytane(stan: Path) -> dict[str, str]:
    return cast("dict[str, str]", json.loads((stan / NAZWA_ZLECENIA_KSIEG).read_text(encoding="utf-8")))


def test_wynik_po_przelaczeniu_pokazuje_otworz_i_cofnij(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    _wynik_pliku(_stan(ust), KOPERTA_WYKONANA)

    tekst = klient.get(ADRES_EKRAN).text

    assert "Firma jest w nowych księgach." in tekst
    assert "Otwórz księgi" in tekst
    assert "Cofnij przełączenie" in tekst
    assert f'action="{ADRES_DALEJ}"' in tekst


def test_dalej_usuwa_wynik_i_wraca_do_listy_firm(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    _wynik_pliku(_stan(ust), KOPERTA_WYKONANA)

    odpowiedz = klient.post(ADRES_DALEJ, data={"csrf": CSRF, "id_polecenia": ID}, headers=NAGLOWEK_ZRODLA)

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/firmy"
    assert not (_stan(ust) / NAZWA_WYNIKU_KSIEG).exists()


def test_wynik_odmowy_pokazuje_przyczyne_i_dalej(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    odmowa = {
        "kod": "przeniesienie.juz_przelaczona",
        "komunikat": "Firma jest już w nowych księgach po innym przełączeniu.",
        "co_dalej": "Pracuj w nowym programie.",
        "pole": None,
        "przepisy": [],
    }
    _wynik_pliku(_stan(ust), {**KOPERTA_WYKONANA, "stan": "odmowa", "wynik": None, "odmowa": [odmowa]})

    tekst = klient.get(ADRES_EKRAN).text

    assert "Firma jest już w nowych księgach po innym przełączeniu." in tekst
    assert "Pracuj w nowym programie." in tekst
    assert f'action="{ADRES_DALEJ}"' in tekst
    assert "Otwórz księgi" not in tekst


def test_zlecenie_bez_wyniku_pokazuje_przerwane_i_nic_nie_uruchamia(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    config = _firma(ust, tmp_path)
    klient = _klient(ust, [])
    assert ust.stan is not None
    ZlecenieKsiag(
        czynnosc="wykonaj",
        config=str(config),
        skrot_raportu=SKROT_RAPORTU,
        potwierdzam=SKROT_PODGLADU,
        id_polecenia=ID,
    ).zapisz(ust.stan)

    tekst = klient.get(ADRES_EKRAN).text

    assert "Przełączanie zostało przerwane." in tekst
    assert "Bieżący stan firmy:" in tekst
    assert f'action="{ADRES_SPRAWDZ}"' in tekst
    assert (_stan(ust) / NAZWA_ZLECENIA_KSIEG).exists()
    assert not (_stan(ust) / NAZWA_WYNIKU_KSIEG).exists()


def test_zatwierdz_przelacz_zapisuje_zlecenie_z_polami_i_konczy_kodem_20(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    zakonczenia: list[int] = []
    klient = _klient(ust, zakonczenia)
    monkeypatch.setattr(przelaczenie, "przygotuj", lambda *_a: _podglad(SKROT_PODGLADU))

    odpowiedz = klient.post(
        ADRES_ZATWIERDZ,
        data={
            "csrf": CSRF,
            "krok": "przelacz",
            "skrot_raportu": SKROT_RAPORTU,
            "skrot_podgladu": SKROT_PODGLADU,
            "id_polecenia": ID,
        },
        headers=NAGLOWEK_ZRODLA,
    )

    assert odpowiedz.status_code == 200
    assert zakonczenia == [20]
    zlecenie = _zlecenie_odczytane(_stan(ust))
    assert set(zlecenie) == {"czynnosc", "config", "skrot_raportu", "potwierdzam", "id_polecenia"}
    assert zlecenie["czynnosc"] == "wykonaj"
    assert zlecenie["skrot_raportu"] == SKROT_RAPORTU
    assert zlecenie["potwierdzam"] == SKROT_PODGLADU
    assert zlecenie["id_polecenia"] == ID
    assert stat.S_IMODE((_stan(ust) / NAZWA_ZLECENIA_KSIEG).stat().st_mode) == 0o600


def test_przelaczenie_z_nieaktualnym_podgladem_nic_nie_zapisuje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    zakonczenia: list[int] = []
    klient = _klient(ust, zakonczenia)
    monkeypatch.setattr(przelaczenie, "przygotuj", lambda *_a: _podglad("inny-podglad"))

    odpowiedz = klient.post(
        ADRES_ZATWIERDZ,
        data={
            "csrf": CSRF,
            "krok": "przelacz",
            "skrot_raportu": SKROT_RAPORTU,
            "skrot_podgladu": SKROT_PODGLADU,
            "id_polecenia": ID,
        },
        headers=NAGLOWEK_ZRODLA,
    )

    assert odpowiedz.status_code == 409
    assert "Nic nie przełączono." in odpowiedz.text
    assert zakonczenia == []
    assert not (_stan(ust) / NAZWA_ZLECENIA_KSIEG).exists()


def test_cofnij_zapisuje_zlecenie_cofnij(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    zakonczenia: list[int] = []
    klient = _klient(ust, zakonczenia)
    monkeypatch.setattr(przelaczenie, "przygotuj", lambda *_a: _podglad_cofniecia(SKROT_PODGLADU))

    odpowiedz = klient.post(
        ADRES_COFNIJ,
        data={"csrf": CSRF, "krok": "cofnij", "skrot_podgladu": SKROT_PODGLADU, "id_polecenia": ID},
        headers=NAGLOWEK_ZRODLA,
    )

    assert odpowiedz.status_code == 200
    assert zakonczenia == [20]
    zlecenie = _zlecenie_odczytane(_stan(ust))
    assert zlecenie["czynnosc"] == "cofnij"
    assert zlecenie["skrot_raportu"] == ""
    assert zlecenie["potwierdzam"] == SKROT_PODGLADU


def test_cofnij_bez_kroku_pokazuje_potwierdzenie_bez_zapisu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    zakonczenia: list[int] = []
    klient = _klient(ust, zakonczenia)
    monkeypatch.setattr(przelaczenie, "przygotuj", lambda *_a: _podglad_cofniecia(SKROT_PODGLADU))

    odpowiedz = klient.post(ADRES_COFNIJ, data={"csrf": CSRF}, headers=NAGLOWEK_ZRODLA)

    assert odpowiedz.status_code == 200
    assert f'value="{SKROT_PODGLADU}"' in odpowiedz.text
    assert zakonczenia == []
    assert not (_stan(ust) / NAZWA_ZLECENIA_KSIEG).exists()


def test_aktualizacja_odmowa_kopii_pokazuje_przyczyne_i_nic_nie_zmienia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    odmowa = Odmowa(
        kod="rdzen.kopia_nieudana",
        komunikat="Nie udało się zrobić kopii bazy.",
        co_dalej="Sprawdź miejsce na dysku i spróbuj ponownie.",
    )
    wynik = Wykonanie(
        id_polecenia=ID,
        operacja="rdzen.baza_aktualizuj",
        stan=StanWykonania.ODMOWA,
        wynik=None,
        odmowa=odmowa.opis(),
        powtorka=False,
    )
    monkeypatch.setattr(przelaczenie, "wykonaj", lambda *_a: wynik)

    odpowiedz = klient.post(ADRES_AKTUALIZUJ, data={"csrf": CSRF, "id_polecenia": ID}, headers=NAGLOWEK_ZRODLA)

    assert "Nie udało się zrobić kopii bazy." in odpowiedz.text
    assert "Sprawdź miejsce na dysku" in odpowiedz.text


def test_aktualizacja_wykonana_wraca_na_ekran_nowe_ksiegi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    wynik = Wykonanie(
        id_polecenia=ID,
        operacja="rdzen.baza_aktualizuj",
        stan=StanWykonania.WYKONANE,
        wynik=None,
        odmowa=None,
        powtorka=False,
    )
    monkeypatch.setattr(przelaczenie, "wykonaj", lambda *_a: wynik)

    odpowiedz = klient.post(ADRES_AKTUALIZUJ, data={"csrf": CSRF, "id_polecenia": ID}, headers=NAGLOWEK_ZRODLA)

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == ADRES_EKRAN


def test_migracje_pokazuja_liste_i_przycisk_aktualizacji(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    monkeypatch.setattr(nowe_ksiegi, "_migracje_do_zrobienia", lambda _stara: ("0042_dodaj_kolumne",))

    tekst = klient.get(ADRES_EKRAN).text

    assert "0042_dodaj_kolumne" in tekst
    assert "Zrób kopię i zaktualizuj" in tekst
    assert f'action="{ADRES_AKTUALIZUJ}"' in tekst


def test_serwer_ma_aktualizacje_i_nie_ma_zgody_ani_przelaczenia(tmp_path: Path) -> None:
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="https://ksiegi.example",
        stan=None,
        zegar=Zegar(),
    )
    # Goły FastAPI, bo fabryka strony wymaga konfiguracji logowania serwera, a tu sprawdzamy tylko trasy
    app = FastAPI()
    przelaczenie.podlacz_przelaczenie(app, ust, lambda _kod: None)
    sciezki = {getattr(trasa, "path", "") for trasa in app.routes}

    assert "/firmy/{id}/nowe-ksiegi/aktualizuj" in sciezki
    assert "/firmy/{id}/nowe-ksiegi/zatwierdz" not in sciezki
    assert "/firmy/{id}/nowe-ksiegi/cofnij" not in sciezki
    assert "/firmy/{id}/nowe-ksiegi/dalej" not in sciezki


def test_fabryka_serwera_sklada_trase_aktualizacji_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przycisk „Zrób kopię i zaktualizuj” na serwerze idzie przez fabrykę dla uvicorn, więc trasa musi być też tam
    sr = srodowisko_bez_operacji(tmp_path)
    prawdziwa = aplikacja.utworz
    monkeypatch.setattr(aplikacja, "zabezpiecz_dziennik", lambda: None)
    monkeypatch.setattr(aplikacja, "srodowisko_programu", lambda: sr)
    monkeypatch.setattr(
        aplikacja, "czytaj_sekcje_strona", lambda _config: SimpleNamespace(origin="https://ksiegi.example")
    )
    # Ekrany programowe czytają rejestr z modułami, a ten test sprawdza tylko trasy, więc ekranów nie ma
    monkeypatch.setattr(aplikacja, "utworz", lambda ust, srodowisko: prawdziwa(ust, srodowisko, ekrany=()))
    monkeypatch.setenv("ELICZYDLO_REJESTR", str(tmp_path / "podmioty.toml"))
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(tmp_path / "config.toml"))

    app = aplikacja.utworz_serwerowa()

    sciezki = {getattr(trasa, "path", "") for trasa in app.routes}
    assert "/firmy/{id}/nowe-ksiegi/aktualizuj" in sciezki
    assert "/firmy/{id}/nowe-ksiegi/zatwierdz" not in sciezki


def test_polecenia_administratora_niosa_skrot_i_id(tmp_path: Path) -> None:
    polecenia = nowe_ksiegi._polecenia_administratora(tmp_path / "config.toml", "a" * 16)

    assert len(polecenia) == 2
    assert polecenia[0].startswith("eliczydlo przeniesienie zatwierdz ")
    assert "--skrot " + "a" * 16 in polecenia[0]
    assert polecenia[1].startswith("eliczydlo przeniesienie wykonaj ")
    assert "--skrot-raportu " + "a" * 16 in polecenia[1]
    for polecenie in polecenia:
        assert len(polecenie.rsplit(" ", 1)[1]) == 32


def _raport_zgodny() -> Raport:
    # Raport z fikcyjnymi sumami, taki jak zapisuje sprawdzenie bez różnic
    return Raport(
        skrot=SKROT_RAPORTU,
        zgodny=True,
        pelny=True,
        brakujace_moduly=(),
        tabele=(DowodTabeli(tabela="faktura", wierszy_przed=3, wierszy_po=3, sumy=(), roznice=()),),
        kontrole=(Suma(nazwa="przychod", przed="1500.00", po="1500.00"),),
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
        odmowy=(),
        niesprawdzone=(),
    )


def test_raport_zgodny_niesie_id_polecenia_do_zgody(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    monkeypatch.setattr(nowe_ksiegi, "_raport_zapisany", lambda _config: _raport_zgodny())

    tekst = klient.get(ADRES_RAPORT).text

    # Zgoda z tego formularza dostaje id, a ponowne wysłanie z tym samym id nie tworzy drugiego zatwierdzenia
    assert re.search(r'name="id_polecenia" value="[0-9a-f]{32}"', tekst) is not None
    assert f'name="skrot_raportu" value="{SKROT_RAPORTU}"' in tekst


def test_zgoda_z_tym_samym_id_idzie_do_operacji_dwa_razy_z_ta_sama_wartoscia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust, [])
    wywolania: list[tuple[str, str]] = []

    def wykonaj_stub(*argumenty: object) -> Wykonanie[object]:
        # Operacja po pierwszym wywołaniu zna id i odpowiada tak samo, więc druga zgoda nie jest nowym zatwierdzeniem
        zlecenie = argumenty[1]
        assert isinstance(zlecenie, Zlecenie)
        wywolania.append((zlecenie.op.klucz, zlecenie.id_polecenia))
        return Wykonanie(
            id_polecenia=zlecenie.id_polecenia,
            operacja=zlecenie.op.klucz,
            stan=StanWykonania.WYKONANE,
            wynik=None,
            odmowa=None,
            powtorka=len(wywolania) > 1,
        )

    monkeypatch.setattr(przelaczenie, "wykonaj", wykonaj_stub)
    monkeypatch.setattr(przelaczenie, "przygotuj", lambda *_a: _podglad(SKROT_PODGLADU))
    dane = {"csrf": CSRF, "skrot_raportu": SKROT_RAPORTU, "id_polecenia": ID}

    pierwsza = klient.post(ADRES_ZATWIERDZ, data=dane, headers=NAGLOWEK_ZRODLA)
    druga = klient.post(ADRES_ZATWIERDZ, data=dane, headers=NAGLOWEK_ZRODLA)

    assert pierwsza.status_code == 200
    assert druga.status_code == 200
    assert "Przełącz" in pierwsza.text
    assert "Przełącz" in druga.text
    assert wywolania == [(ZATWIERDZ.klucz, ID), (ZATWIERDZ.klucz, ID)]
