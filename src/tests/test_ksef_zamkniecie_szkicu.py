"""Zamknięcie szkicu po próbie bez wyniku, którego nie da się ponowić.

Szkic zamyka się jako `odrzucona` z powodem, po tym jak KSeF został zapytany o tę próbę. Sieć KSeF jest zatrzaśnięta
atrapą: liczy się, ile razy poszło zapytanie o metadane i jakie wiersze zostały w bazie. Odmowy stoją przed
jakimkolwiek zapisem, więc przy każdej z nich stan bazy ma być taki jak przed wywołaniem.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.test_ksef_tresc_po_probie import (  # noqa: F401  (fixtury pytest)
    _ProcesZabityWTrakcieZadania,
    _biala_lista_bez_sieci,
    _wystaw,
    _ustaw_zegar,
    cfg,
    conn,
    wysylki,
)
from tests.conftest import kontekst_testowy

_PROBA_ROZPOCZETA = datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def zapytania(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Atrapa odpytania KSeF: liczba żądań i wynik, który zwróci (lista faktur albo wyjątek)."""
    stan: dict[str, object] = {"liczba": 0, "faktury": [], "blad": None, "tylko_wywolanie": None}
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )

    def _zapytaj(*_a, **_k):
        stan["liczba"] = int(stan["liczba"]) + 1
        if stan["blad"] is not None:
            raise stan["blad"]  # type: ignore[misc]
        # Zapytanie o jedną próbę zwraca fakturę tylko wtedy, gdy test wskazał jego numer; reszta dostaje pustą listę.
        if stan["tylko_wywolanie"] is not None and stan["liczba"] != stan["tylko_wywolanie"]:
            return []
        return list(stan["faktury"])  # type: ignore[arg-type]

    monkeypatch.setattr(ksef_rozstrzygnij, "_zapytaj_o_nasze_faktury", _zapytaj)
    return stan


def _szkic_po_probie(cfg, conn, wysylki, monkeypatch) -> int:
    """Szkic z OTWARTĄ próbą bez wyniku: wysyłka pada zerwaniem, a próba nie została zamknięta. To jest stan wejściowy
    zamknięcia szkicu. Zwraca id faktury. Czas próby jest ustawiony w bazie na `_PROBA_ROZPOCZETA`, żeby karencja nie
    zależała od zegara systemowego."""
    _ustaw_zegar(monkeypatch, godzina=10)
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        _wystaw(cfg, conn, "500.00")
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.execute(
        "UPDATE proba_wysylki_ksef SET rozpoczeto_ts = '2026-08-25T10:00:00.000Z' WHERE id = ?", (proba_id,)
    )
    conn.commit()
    return int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])


def _stan(conn, faktura_id: int) -> tuple:
    """Wiersz faktury i wiersze prób oraz dziennika, których odmowa nie może ruszyć."""
    faktura = conn.execute(
        "SELECT numer, status, powod_odrzucenia, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    proba = conn.execute(
        "SELECT zakonczono_ts, wynik FROM proba_wysylki_ksef WHERE faktura_id = ? ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    dziennik = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_szkic_zamkniety'"
    ).fetchone()[0]
    return tuple(faktura), tuple(proba), dziennik


def _teraz_po_karencji() -> datetime:
    return _PROBA_ROZPOCZETA + timedelta(hours=2)


def test_bez_potwierdzenia_odmawia_przed_kontaktem_z_ksef(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg, conn, faktura_id, kontekst=kontekst_testowy(), uzasadnienie="sprawdzono", potwierdzono=False
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 0, "bez potwierdzenia nie wolno pytać KSeF"
    assert _stan(conn, faktura_id) == przed


def test_bez_uzasadnienia_odmawia_przed_kontaktem_z_ksef(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg, conn, faktura_id, kontekst=kontekst_testowy(), uzasadnienie="   ", potwierdzono=True
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 0
    assert _stan(conn, faktura_id) == przed


def test_ksef_zna_fakture_odmawia_i_nic_nie_zamyka(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    przed = _stan(conn, faktura_id)
    zapytania["faktury"] = [
        {"ksefNumber": "1122003017-260825-ABCDEF123456-01", "invoiceNumber": "FV/2026/1", "sellerNip": "1122003017"}
    ]
    monkeypatch.setattr(ksef_rozstrzygnij, "_dopasuj", lambda faktury, numer, nip: list(faktury))

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono w aplikacji",
            potwierdzono=True,
            teraz=_teraz_po_karencji(),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 1
    assert _stan(conn, faktura_id) == przed, "przy znalezionej fakturze nic nie wolno zapisać"


def test_ksef_nie_odpowiada_odmawia_i_nic_nie_zamyka(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    przed = _stan(conn, faktura_id)
    zapytania["blad"] = ConnectionError("brak połączenia z KSeF")

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg, conn, faktura_id, kontekst=kontekst_testowy(), uzasadnienie="sprawdzono", potwierdzono=True
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 1
    assert _stan(conn, faktura_id) == przed, "bez pewnej odpowiedzi szkic zostaje bez zmian"


def test_przed_karencja_odmawia_nawet_gdy_faktury_nie_ma(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    przed = _stan(conn, faktura_id)
    zapytania["faktury"] = []

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=_PROBA_ROZPOCZETA + timedelta(minutes=5),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert _stan(conn, faktura_id) == przed


def test_pewny_brak_faktury_zamyka_szkic_jako_odrzucona_i_zapisuje_dziennik(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    zapytania["faktury"] = []

    wynik = uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        uzasadnienie="sprawdzono w aplikacji KSeF: faktury nie ma w oknie",
        potwierdzono=True,
        teraz=_teraz_po_karencji(),
    )

    assert wynik.rozstrzygniecie.wynik == "odrzucona"
    assert zapytania["liczba"] == 1
    assert len(wysylki) == 1, "zamknięcie szkicu nie wysyła faktury ponownie"
    status, powod, nr_ksef = conn.execute(
        "SELECT status, powod_odrzucenia, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert status == "odrzucona"
    assert powod and "nie da się ponowić" in powod
    assert nr_ksef is None
    proba_wynik, proba_zamknieta = conn.execute(
        "SELECT wynik, zakonczono_ts FROM proba_wysylki_ksef WHERE faktura_id = ? ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    assert proba_wynik == "odrzucona"
    assert proba_zamknieta is not None
    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_szkic_zamkniety'"
    ).fetchall()
    assert len(wpisy) == 1
    assert '"robocza"' in wpisy[0][0] and '"odrzucona"' in wpisy[0][1]
    assert "sprawdzono w aplikacji KSeF" in wpisy[0][1]


def test_zamkniety_szkic_nie_blokuje_zastepczej_i_nie_zamyka_sie_drugi_raz(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    zapytania["faktury"] = []
    uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        uzasadnienie="sprawdzono",
        potwierdzono=True,
        teraz=_teraz_po_karencji(),
    )
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as drugi:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=_teraz_po_karencji(),
        )

    assert drugi.value.kod == "ksef.zamknij_szkic"
    assert _stan(conn, faktura_id) == przed
    assert len(wysylki) == 1


def test_szkic_offline_odmawia_przed_pytaniem_ksef_i_mowi_o_zastepczej(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'offline' WHERE id = ?", (faktura_id,))
    conn.commit()
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=_teraz_po_karencji(),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert "--zastepuje" in str(odmowa.value)
    assert zapytania["liczba"] == 0, "szkic offline nie pyta KSeF"
    assert _stan(conn, faktura_id)[0][1] == "offline"
    assert przed[2] == _stan(conn, faktura_id)[2]


def test_proba_z_duplikatem_440_odmawia_zamkniecia_bez_pytania_ksef(cfg, conn, wysylki, monkeypatch, zapytania):
    """Szkic, którego próba dostała duplikat (440), nie zamyka się jako odrzucony, nawet po karencji i przy pustych
    metadanych: numer jest zajęty przez inny dokument. Odmowa idzie przed pytaniem do KSeF i nic nie zapisuje."""
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    conn.execute(
        "UPDATE proba_wysylki_ksef SET szczegoly = 'ksef.duplikat_w_ksef: duplikat' WHERE faktura_id = ?", (faktura_id,)
    )
    przed = _stan(conn, faktura_id)
    zapytania["faktury"] = []

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono w aplikacji KSeF",
            potwierdzono=True,
            teraz=_teraz_po_karencji(),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert "ksef rozstrzygnij-recznie" in str(odmowa.value)
    assert "ksef odrzuc-numer-zajety" in str(odmowa.value)
    assert zapytania["liczba"] == 0, "przy duplikacie KSeF nie jest pytany o szkic"
    assert _stan(conn, faktura_id) == przed


def _zamknieta_niedoszla(cfg, conn, wysylki, monkeypatch, zapytania) -> int:
    """Szkic, którego jedyna próba jest zamknięta jako „nie doszła” (wynik `blad`). Zwraca id faktury."""
    faktura_id = _szkic_po_probie(cfg, conn, wysylki, monkeypatch)
    proba_id = conn.execute(
        "SELECT id FROM proba_wysylki_ksef WHERE faktura_id = ? ORDER BY id DESC LIMIT 1", (faktura_id,)
    ).fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    zapytania["faktury"] = []
    return faktura_id


def _wiersz_proby(conn, faktura_id: int) -> tuple:
    return tuple(
        conn.execute(
            "SELECT id, wynik, zakonczono_ts, rozpoczeto_ts, szczegoly FROM proba_wysylki_ksef WHERE faktura_id = ? "
            "ORDER BY id",
            (faktura_id,),
        ).fetchall()
    )


def test_proba_niedoszla_zamyka_szkic_i_nie_zmienia_wiersza_proby(cfg, conn, wysylki, monkeypatch, zapytania):
    faktura_id = _zamknieta_niedoszla(cfg, conn, wysylki, monkeypatch, zapytania)
    proba_przed = _wiersz_proby(conn, faktura_id)
    assert proba_przed[0][1] == "blad"

    wynik = uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        uzasadnienie="sprawdzono w aplikacji KSeF: faktury nie ma",
        potwierdzono=True,
        teraz=_teraz_po_karencji(),
    )

    assert wynik.rozstrzygniecie.wynik == "odrzucona"
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "odrzucona"
    assert _wiersz_proby(conn, faktura_id) == proba_przed, "zamknięta próba zostaje z historią: wynik i czas bez zmian"
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    assert f"--zastepuje {numer}" in wynik.zamiast, "po próbie zastępczą wystawia się za numer szkicu"
    assert zapytania["liczba"] == 1
    assert len(wysylki) == 1, "zamknięcie szkicu nie wysyła faktury"


def test_nowsza_proba_powstala_w_trakcie_odmawia(cfg, conn, wysylki, monkeypatch, zapytania):
    """Między odpytaniem KSeF a zapisem pojawia się nowsza próba tej faktury: stan się zmienił, więc nic nie zamykamy."""
    faktura_id = _zamknieta_niedoszla(cfg, conn, wysylki, monkeypatch, zapytania)
    przed = _stan(conn, faktura_id)

    def _zapytanie_z_nowsza_proba(*_a, **_k):
        conn.execute(
            "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
            "VALUES (?, 'test', '2026-08-25T10:30:00.000Z')",
            (faktura_id,),
        )
        conn.commit()
        return []

    monkeypatch.setattr(ksef_rozstrzygnij, "_zapytaj_o_nasze_faktury", _zapytanie_z_nowsza_proba)
    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=_teraz_po_karencji(),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "robocza"
    assert _liczba_prob(conn, faktura_id) == 2
    assert przed[0] == _stan(conn, faktura_id)[0]


def _liczba_prob(conn, faktura_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ?", (faktura_id,)).fetchone()[0]


def test_dwie_proby_i_ksef_zna_fakture_z_pierwszej_odmawia(cfg, conn, wysylki, monkeypatch, zapytania):
    """Dwie próby tej samej faktury: pierwsza „nie doszła”, druga otwarta. Program pyta KSeF osobno o każdą próbę,
    więc są dwa zapytania. Faktura zwracana jest tylko w oknie pierwszej próby, więc odmowa idzie z niego, a nie z obu."""
    faktura_id = _zamknieta_niedoszla(cfg, conn, wysylki, monkeypatch, zapytania)
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
        "VALUES (?, 'test', '2026-08-25T11:00:00.000Z')",
        (faktura_id,),
    )
    conn.commit()
    przed = _stan(conn, faktura_id)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    zapytania["faktury"] = [
        {"ksefNumber": "1122003017-260825-ABCDEF123456-01", "invoiceNumber": numer, "seller": {"nip": "1122003017"}}
    ]
    zapytania["blad"] = None
    zapytania["tylko_wywolanie"] = 1

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=datetime(2026, 8, 25, 14, 0, 0, tzinfo=timezone.utc),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 2, "KSeF pytany osobno o każdą próbę: dwa zapytania"
    assert _stan(conn, faktura_id) == przed
    assert str(odmowa.value).count("1122003017-260825-ABCDEF123456-01") == 1


def test_ten_sam_numer_ksef_z_dwoch_okien_nie_powtarza_sie_w_odmowie(cfg, conn, wysylki, monkeypatch, zapytania):
    """Obie próby znajdują tę samą fakturę (okna nachodzą na siebie). Odmowa podaje jej numer KSeF raz."""
    faktura_id = _zamknieta_niedoszla(cfg, conn, wysylki, monkeypatch, zapytania)
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
        "VALUES (?, 'test', '2026-08-25T11:00:00.000Z')",
        (faktura_id,),
    )
    conn.commit()
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    zapytania["faktury"] = [
        {"ksefNumber": "1122003017-260825-ABCDEF123456-01", "invoiceNumber": numer, "seller": {"nip": "1122003017"}}
    ]
    zapytania["blad"] = None

    with pytest.raises(KsefError) as odmowa:
        uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            uzasadnienie="sprawdzono",
            potwierdzono=True,
            teraz=datetime(2026, 8, 25, 14, 0, 0, tzinfo=timezone.utc),
        )

    assert odmowa.value.kod == "ksef.zamknij_szkic"
    assert zapytania["liczba"] == 2
    assert str(odmowa.value).count("1122003017-260825-ABCDEF123456-01") == 1
