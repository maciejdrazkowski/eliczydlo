"""`podatki profil zapisz`/`zaplanuj-zmiane`/`pokaz`/`historia` z wiersza
poleceń.

Do tej zmiany `uslugi.podatki.zapisz_profil_podatkowy`/
`zaplanuj_zmiane_profilu` istniały wyłącznie w warstwie usług, wołane
jedynie z testów (`test_uslugi_podatki_kartoteki.py`) — właściciel nie
miał JAK założyć profilu podatkowego, ani przez GUI (ekran 21 nigdy nie
powstał), ani przez CLI (rozpoznanie, że usunięcie
`Konfiguracja.status_vat`/`.kod_urzedu_skarbowego` jest niemożliwe,
dopóki nie ma czym zasilić profilu). `podatki.profil.status_vat_biezacy`/
`kod_urzedu_dla_okresu` (/) już umiały czytać profil z
pierwszeństwem nad `config.toml` — ale sprawne były i nieosiągalne
naraz, bo tabela `profil_podatkowy` była zawsze pusta.

Dowód jest od strony ODBIORCY (`status_vat_biezacy`/
`kod_urzedu_dla_okresu`), nie od strony samego zapisu — reguła
obowiązująca w zespole od — i najmocniejszy, gdy `config.toml` i
profil mówią co innego: wtedy sama zgodność wyniku nie jest przypadkiem.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        # `status_vat`/`kod_urzedu_skarbowego` CELOWO ustawione na wartości
        # RÓŻNE od tych, które testy niżej zapiszą w profilu — dowód
        # pierwszeństwa jest mocny tylko wtedy, gdy oba źródła NIE
        # zgadzają się same z siebie.
        'status_vat = "niezarejestrowany"\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _polacz(repo: Path):
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    return cfg, conn


_ZAPISZ_LINIOWY = (
    "podatki", "profil", "zapisz",
    "--od", "2026-01-01",
    "--forma-opodatkowania", "liniowy",
    "--status-vat", "czynny",
    "--czestotliwosc-jpk", "miesieczna",
    "--kod-urzedu-skarbowego", "1435",
    "--nazwa-urzedu", "US Test",
    "--adres-urzedu", "ul. Testowa 1",
)


def test_zapisz_status_vat_biezacy_czyta_z_profilu_nie_config(repo, capsys):
    kod = _uruchom(repo, *_ZAPISZ_LINIOWY)

    assert kod == 0
    assert "Zapisano profil podatkowy nr 1" in capsys.readouterr().out

    cfg, conn = _polacz(repo)
    try:
        # `config.toml` mówi "niezarejestrowany" (patrz fixture `repo`) —
        # gdyby ta funkcja czytała stamtąd, dostalibyśmy właśnie to.
        assert cfg.status_vat == "niezarejestrowany"
        assert podatki_profil.status_vat_biezacy(cfg, conn, date(2026, 6, 1)) == "czynny"
    finally:
        conn.close()


def test_zapisz_kod_urzedu_dla_okresu_czyta_z_profilu_nie_config(repo):
    kod = _uruchom(repo, *_ZAPISZ_LINIOWY)
    assert kod == 0

    cfg, conn = _polacz(repo)
    try:
        # `config.toml` mówi "0202" (patrz fixture `repo`) — profil "1435".
        assert cfg.kod_urzedu_skarbowego == "0202"
        wynik = podatki_profil.kod_urzedu_dla_okresu(
            cfg,
            conn,
            pierwszy_dzien_okresu=date(2026, 6, 1),
            ostatni_dzien_okresu=date(2026, 6, 30),
            data_wytworzenia=date(2026, 7, 5),
        )
        assert wynik == "1435"
    finally:
        conn.close()


def test_zapisz_brakujacego_pola_argparse_nazywa_dokladnie_ten_flag(repo, capsys):
    argv = list(_ZAPISZ_LINIOWY)
    # Usuń "--adres-urzedu" i jego wartość — jedyne brakujące pole.
    idx = argv.index("--adres-urzedu")
    del argv[idx:idx + 2]

    with pytest.raises(SystemExit) as wyjatek:
        _uruchom(repo, *argv)

    assert wyjatek.value.code == 2
    blad = capsys.readouterr().err
    # Ostatnia linia to konkretny błąd argparse, nie baner "usage:" wyżej
    # (ten wymienia WSZYSTKIE flagi zawsze, niezależnie od tego, co
    # brakuje — sprawdzanie go dałoby fałszywy alarm).
    linia_bledu = blad.strip().splitlines()[-1]
    assert "error: the following arguments are required: --adres-urzedu" in linia_bledu
    # Żadnego INNEGO wymaganego pola nie brakuje w tym wywołaniu — komunikat
    # ma wskazać TYLKO to jedno, nie generyczne "profil niepełny".
    assert "--forma-opodatkowania" not in linia_bledu
    assert "--kod-urzedu-skarbowego" not in linia_bledu


def test_zapisz_puste_pole_wolnotekstowe_wskazuje_ktore_po_nazwie(repo, capsys):
    argv = list(_ZAPISZ_LINIOWY)
    idx = argv.index("--nazwa-urzedu")
    argv[idx + 1] = "   "  # same białe znaki — `.strip` w `_sprawdz_pola` je odrzuca

    kod = _uruchom(repo, *argv)

    assert kod == 1
    blad = capsys.readouterr().out
    assert "BŁĄD" in blad
    assert "Nazwa urzędu skarbowego nie może być pusta" in blad


def test_zapisz_drugi_raz_bez_zaplanuj_zmiane_odmawia(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-08-01",
        "--forma-opodatkowania", "skala",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


_ZAPISZ_KWARTALNA = (
    "podatki", "profil", "zapisz",
    "--od", "2026-01-01",
    "--forma-opodatkowania", "liniowy",
    "--status-vat", "czynny",
    "--czestotliwosc-jpk", "kwartalna",
    "--metoda-kasowa", "nie",
    "--kod-urzedu-skarbowego", "1435",
    "--nazwa-urzedu", "US Test",
    "--adres-urzedu", "ul. Testowa 1",
)


def _zaplanuj_miesieczna_od_lipca(*podstawa: str) -> tuple[str, ...]:
    return (
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2026-07-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
        *podstawa,
    )


def test_powrot_po_dwoch_kwartalach_bez_podstawy_odmawia_i_wymienia_podstawy(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_KWARTALNA) == 0
    capsys.readouterr()

    kod = _uruchom(repo, *_zaplanuj_miesieczna_od_lipca())

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "najwcześniej od 2027-01-01" in wyjscie
    for podstawa in ("prog_zal15", "import_33a", "brak_terminala", "limit_sprzedazy"):
        assert podstawa in wyjscie


def test_powrot_po_dwoch_kwartalach_z_podstawa_progu_przechodzi_i_trafia_do_dziennika(repo, capsys):
    import json

    assert _uruchom(repo, *_ZAPISZ_KWARTALNA) == 0
    capsys.readouterr()

    kod = _uruchom(repo, *_zaplanuj_miesieczna_od_lipca("--podstawa-przejscia", "prog_zal15"))

    assert kod == 0
    assert "Podstawa przejścia: prog_zal15" in capsys.readouterr().out
    cfg, conn = _polacz(repo)
    try:
        dane_po = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'profil_podatkowy_zmiana_zaplanowana' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(dane_po)["podstawa_przejscia"] == "prog_zal15"


def test_powrot_po_dwoch_kwartalach_z_limitem_sprzedazy_przechodzi_i_trafia_do_dziennika(repo, capsys):
    import json

    assert _uruchom(repo, *_ZAPISZ_KWARTALNA) == 0
    capsys.readouterr()

    kod = _uruchom(repo, *_zaplanuj_miesieczna_od_lipca("--podstawa-przejscia", "limit_sprzedazy"))

    assert kod == 0
    assert "Podstawa przejścia: limit_sprzedazy" in capsys.readouterr().out
    cfg, conn = _polacz(repo)
    try:
        dane_po = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'profil_podatkowy_zmiana_zaplanowana' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(dane_po)["podstawa_przejscia"] == "limit_sprzedazy"


def test_powrot_po_dwoch_kwartalach_dobrowolnie_odmawia(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_KWARTALNA) == 0
    capsys.readouterr()

    kod = _uruchom(repo, *_zaplanuj_miesieczna_od_lipca("--podstawa-przejscia", "dobrowolny"))

    assert kod == 1
    assert "Dobrowolny powrót" in capsys.readouterr().out


def _kwartalna_od(data: str) -> tuple[str, ...]:
    argv = list(_ZAPISZ_KWARTALNA)
    argv[argv.index("2026-01-01")] = data
    return tuple(argv)


def _zapytaj_profile(repo: Path, kolumny: str) -> list[tuple]:
    _cfg, conn = _polacz(repo)
    try:
        return [tuple(w) for w in conn.execute(f"SELECT {kolumny} FROM profil_podatkowy ORDER BY obowiazuje_od").fetchall()]
    finally:
        conn.close()


def test_popraw_powrotu_z_cli_wymaga_podstawy_i_przyjmuje_ja(repo, capsys):
    # Seria kwartalna zaczyna się 1.07.2025, więc art. 99 ust. 4 ustawy o VAT wpuszcza miesięczne od 1.07.2026. Bez
    # podstawy korekta odmawia, z podstawą progu załącznika nr 15 (art. 99 ust. 3c) przechodzi.
    assert _uruchom(repo, *_kwartalna_od("2025-07-01")) == 0
    assert _uruchom(
        repo,
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2026-01-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "kwartalna",
        "--metoda-kasowa", "nie",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    ) == 0
    capsys.readouterr()
    korekta = (
        "podatki", "profil", "popraw", "--id", "2",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )

    kod = _uruchom(repo, *korekta)

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie and "najwcześniej od 2026-07-01" in wyjscie
    assert _zapytaj_profile(repo, "obowiazuje_od, czestotliwosc_jpk") == [
        ("2025-07-01", "kwartalna"), ("2026-01-01", "kwartalna"),
    ]

    assert _uruchom(repo, *korekta, "--podstawa-przejscia", "prog_zal15") == 0
    assert _zapytaj_profile(repo, "obowiazuje_od, czestotliwosc_jpk") == [
        ("2025-07-01", "kwartalna"), ("2026-01-01", "miesieczna"),
    ]


def test_zaplanuj_zmiane_z_cli_wyczysc_nip_kasuje_tylko_z_flaga(repo, capsys):
    # Bez flagi nowy profil dziedziczy NIP z poprzedniego. `--wyczysc-nip` kasuje go w nowym profilu, a stary zostaje.
    assert _uruchom(repo, *_ZAPISZ_LINIOWY, "--nip-urzedu", "1234567890") == 0
    capsys.readouterr()
    zmiana = (
        "podatki", "profil", "zaplanuj-zmiane",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert _uruchom(repo, *zmiana, "--od", "2026-07-01") == 0
    assert _zapytaj_profile(repo, "obowiazuje_od, nip_urzedu") == [
        ("2026-01-01", "1234567890"), ("2026-07-01", "1234567890"),
    ]

    assert _uruchom(repo, *zmiana, "--od", "2026-10-01", "--wyczysc-nip") == 0
    assert _zapytaj_profile(repo, "obowiazuje_od, nip_urzedu") == [
        ("2026-01-01", "1234567890"), ("2026-07-01", "1234567890"), ("2026-10-01", None),
    ]


def test_zaplanuj_zmiane_domyka_poprzedni_profil_bez_wplywu_na_przeszlosc(repo):
    """Sedno, nie dodatek: zmiana formy opodatkowania od nowej daty
    nie ma nadpisywać stanu bieżącego ani cofać się do zamkniętych
    miesięcy. Zmiana liniowy→skala wchodzi od 1 stycznia (art. 9a PIT),
    więc test używa 2027-01-01; wcześniejszą datę odmawia test niżej."""
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    kod = _uruchom(
        repo,
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2027-01-01",
        "--forma-opodatkowania", "skala",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )
    assert kod == 0

    cfg, conn = _polacz(repo)
    try:
        # Marzec należy jeszcze do profilu liniowego sprzed zmiany.
        profil_marzec = podatki_profil.obowiazujacy(conn, date(2026, 3, 1))
        assert profil_marzec.forma_opodatkowania == "liniowy"
        # Grudzień 2026 nadal liniowy, bo nowy profil zaczyna się 1 stycznia 2027.
        profil_grudzien = podatki_profil.obowiazujacy(conn, date(2026, 12, 31))
        assert profil_grudzien.forma_opodatkowania == "liniowy"
        profil_styczen = podatki_profil.obowiazujacy(conn, date(2027, 1, 1))
        assert profil_styczen.forma_opodatkowania == "skala"
    finally:
        conn.close()


def test_zaplanuj_zmiane_z_data_wsteczna_mowi_to_samo_co_okno_i_strona(repo, capsys):
    """Data wsteczna 1.07.2026 przy profilu liniowym od 1.01.2026: wyjście CLI podaje przeliczenie od tej daty tak
    jak okno i strona (także miesiące bez złożonego pliku), odmowy po zeznaniu i JPK, korektę DRA i zdanie o 1 stycznia.
    Stare zdanie „Zakończone miesiące nie są przeliczane wstecz” przeczyło oknu i stronie, więc asercja na nie pada na nim."""
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2026-07-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "Data wsteczna przelicza od tej daty rozliczenia, także miesiące, za które nie złożono pliku." in wydruk
    assert "Po złożonym zeznaniu rocznym program odmawia zmiany." in wydruk
    assert "Po złożonej DRA zmiana formy wymaga korekty DRA." in wydruk
    assert "Zmiana formy od 1 stycznia przestawia też profile tego roku." in wydruk
    assert "nie są przeliczane wstecz" not in wydruk


def test_zaplanuj_zmiane_liniowy_na_skale_w_srodku_roku_odmawia(repo, capsys):
    """Zmiana liniowy→skala od 1 lipca 2026 jest odmawiana (art. 9a PIT): rok miałby dwie formy,
    a program nie ma usunięcia ani poprawy formy w istniejącym profilu. Profil zostaje bez zmian."""
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2026-07-01",
        "--forma-opodatkowania", "skala",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 1
    blad = capsys.readouterr().out
    assert "BŁĄD" in blad
    assert "tylko od 1 stycznia" in blad
    cfg, conn = _polacz(repo)
    try:
        assert [p.forma_opodatkowania for p in podatki_profil.lista(conn)] == ["liniowy"]
    finally:
        conn.close()


def test_pokaz_pusty_gdy_brak_profilu(repo, capsys):
    kod = _uruchom(repo, "podatki", "profil", "pokaz", "--na-dzien", "2026-06-01")

    assert kod == 0
    assert "tabela jest pusta" in capsys.readouterr().out


def test_pokaz_wskazuje_biezacy_po_zapisie(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "pokaz", "--na-dzien", "2026-06-01")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "BIEŻĄCY" in wyjscie
    assert "PIT liniowy" in wyjscie


def test_pokaz_podaje_odpowiedz_o_wczesniejszej_dzialalnosci_nie_podano(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "pokaz", "--na-dzien", "2026-06-01")

    assert kod == 0
    assert "wcześniejsza działalność: nie podano" in capsys.readouterr().out


def test_pokaz_podaje_zapisana_odpowiedz_o_wczesniejszej_dzialalnosci(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY, "--wczesniejsza-dzialalnosc", "nie") == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "pokaz", "--na-dzien", "2026-06-01")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "wcześniejsza działalność: nie\n" in wyjscie
    assert "nie podano" not in wyjscie


def test_historia_pokazuje_wpis_po_zapisie(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "historia", "--id", "1")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "profil_podatkowy_zapisany" in wyjscie


def test_status_vat_na_dzien_po_zapisie_profilu(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "status", "--na-dzien", "2026-06-01")

    assert kod == 0
    assert capsys.readouterr().out.strip() == "Status VAT na 2026-06-01: czynny"


def test_historia_pustego_profilu_nie_udaje_bledu(repo, capsys):
    kod = _uruchom(repo, "podatki", "profil", "historia", "--id", "999")

    assert kod == 0
    assert "Brak wpisów historii" in capsys.readouterr().out


# --- Ostrzeżenie o niezgodności nazwy urzędu z wykazem, dowód od
# strony ODBIORCY: CLI drukuje wynik warstwy usług, nie sam fakt, że
# funkcja liczy `ostrzezenia` wewnętrznie (dokładnie lekcja z — `print`
# w warstwie usług nikt by nie zobaczył, więc `WynikZapisuProfilu.
# ostrzezenia` musi trafić do CLI, a CLI musi je wypisać). Wykaz sprawdzany jest na dzień
# dzisiejszy, nie na datę `--od`, więc data profilu nie zmienia ostrzeżenia.


def test_zapisz_kod_w_wykazie_nazwa_niezgodna_drukuje_ostrzezenie(repo, capsys):
    kod = _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-09-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Zupełnie Inny",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wyjscie
    assert "1435" in wyjscie
    assert "PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE" in wyjscie


def test_zapisz_kod_w_wykazie_nazwa_zgodna_bez_ostrzezenia(repo, capsys):
    kod = _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-09-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 0
    # Start 1.01.2026, profil od 1.09.2026: nazwa zgodna z wykazem, więc jedynym ostrzeżeniem jest luka.
    wyjscie = capsys.readouterr().out
    assert "naprawdę ten sam urząd" not in wyjscie
    assert "Najwcześniejszy profil zaczyna się 2026-09-01" in wyjscie


def test_zapisz_kod_spoza_wykazu_bez_ostrzezenia_bo_nie_bylo_czego_sprawdzic(repo, capsys):
    """Odróżnij od testu wyżej (nazwa zgodna): tu kodu 9999 wcale nie ma
    w wykazie, więc nie ma z czym porównać podanej nazwy."""
    kod = _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-09-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "9999",
        "--nazwa-urzedu", "Cokolwiek Zupełnie Innego",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 0
    # Kod spoza wykazu nie daje ostrzeżenia o nazwie. Jedynym ostrzeżeniem jest luka przed profilem od 1.09.2026.
    wyjscie = capsys.readouterr().out
    assert "naprawdę ten sam urząd" not in wyjscie
    assert "Najwcześniejszy profil zaczyna się 2026-09-01" in wyjscie


def test_zaplanuj_zmiane_kod_w_wykazie_nazwa_niezgodna_drukuje_ostrzezenie(repo, capsys):
    assert _uruchom(repo, *_ZAPISZ_LINIOWY) == 0
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "podatki", "profil", "zaplanuj-zmiane",
        "--od", "2027-01-01",
        "--forma-opodatkowania", "skala",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "0202",
        "--nazwa-urzedu", "Zupełnie Inny Urząd",
        "--adres-urzedu", "ul. Testowa 1",
    )

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wyjscie
    assert "0202" in wyjscie
    assert "URZĄD SKARBOWY W BOLESŁAWCU" in wyjscie


# --- odpowiedź o metodzie kasowej w istniejącym profilu (art. 21 ust. 1 ustawy o VAT) ---

_ZAPISZ_KWARTALNY = (
    "podatki", "profil", "zapisz",
    "--od", "2026-01-01",
    "--forma-opodatkowania", "liniowy",
    "--status-vat", "czynny",
    "--czestotliwosc-jpk", "kwartalna",
    "--kod-urzedu-skarbowego", "1435",
    "--nazwa-urzedu", "US Test",
    "--adres-urzedu", "ul. Testowa 1",
)


def _metoda_kasowa_profilu_1(repo: Path) -> int | None:
    cfg, conn = _polacz(repo)
    try:
        wiersz = conn.execute("SELECT metoda_kasowa FROM profil_podatkowy WHERE id = 1").fetchone()
    finally:
        conn.close()
    return wiersz[0]


def test_popraw_z_cli_przyjmuje_metode_kasowa_i_czysci_nip_tylko_jawnie(repo, capsys):
    """`popraw` bez `--nip-urzedu` zostawia zapisany NIP, `--wyczysc-nip` kasuje go jawnie,
    a `--metoda-kasowa` przyjmuje się, gdy zapisanej jeszcze nie ma. Przed poprawką `popraw` nie znał tych opcji."""
    assert _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-01-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "niezarejestrowany",
        "--czestotliwosc-jpk", "kwartalna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
        "--nip-urzedu", "1234567890",
    ) == 0
    capsys.readouterr()

    kod_bez_wyczyszczenia = _uruchom(
        repo,
        "podatki", "profil", "popraw", "--id", "1",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "kwartalna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
        "--metoda-kasowa", "tak",
    )
    assert kod_bez_wyczyszczenia == 0
    _cfg, conn = _polacz(repo)
    try:
        po_zwyklej_korekcie = conn.execute("SELECT nip_urzedu, metoda_kasowa FROM profil_podatkowy").fetchone()
    finally:
        conn.close()
    assert tuple(po_zwyklej_korekcie) == ("1234567890", 1)

    kod = _uruchom(
        repo,
        "podatki", "profil", "popraw", "--id", "1",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "kwartalna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
        "--wyczysc-nip",
    )
    assert kod == 0
    _cfg, conn = _polacz(repo)
    try:
        nip = conn.execute("SELECT nip_urzedu FROM profil_podatkowy").fetchone()[0]
    finally:
        conn.close()
    assert nip is None


def _wczesniejsza_profilu_1(repo: Path) -> int | None:
    _cfg, conn = _polacz(repo)
    try:
        wiersz = conn.execute("SELECT wczesniejsza_dzialalnosc FROM profil_podatkowy WHERE id = 1").fetchone()
    finally:
        conn.close()
    return wiersz[0]


def test_popraw_z_cli_wpisuje_wczesniejsza_dzialalnosc(repo, capsys):
    """Kwartalny profil zapisany bez odpowiedzi o wcześniejszej działalności ma NULL. `popraw
    --wczesniejsza-dzialalnosc nie` wpisuje 0 i nie rusza reszty profilu. Przed tą zmianą `popraw` nie znał tej opcji."""
    assert _uruchom(repo, *_ZAPISZ_KWARTALNY, "--metoda-kasowa", "nie") == 0
    assert _wczesniejsza_profilu_1(repo) is None
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "podatki", "profil", "popraw", "--id", "1",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "kwartalna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
        "--wczesniejsza-dzialalnosc", "nie",
    )

    assert kod == 0
    assert _wczesniejsza_profilu_1(repo) == 0


def test_popraw_z_cli_samą_odpowiedzią_nie_wymaga_reszty_pol(repo, capsys):
    """Bez `--forma-opodatkowania`, `--status-vat`, `--czestotliwosc-jpk` i danych urzędu `popraw` przyjmuje samą odpowiedź:
    brak wyboru to „bez zmian”. Tak wskazuje naprawa z odmowy braku odpowiedzi (`skrzynka`). Liczby: przed korektą profil
    kwartalny, czynny, urząd 1435; po korekcie te same wartości i wczesniejsza 0."""
    assert _uruchom(repo, *_ZAPISZ_KWARTALNY, "--metoda-kasowa", "nie") == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "popraw", "--id", "1", "--wczesniejsza-dzialalnosc", "nie")

    assert kod == 0
    assert _wczesniejsza_profilu_1(repo) == 0
    _cfg, conn = _polacz(repo)
    try:
        wiersz = conn.execute(
            "SELECT forma_opodatkowania, status_vat, czestotliwosc_jpk, kod_urzedu_skarbowego "
            "FROM profil_podatkowy WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("liniowy", "czynny", "kwartalna", "1435")


def test_ustaw_metode_kasowa_zapisuje_wiersz_profilu_i_dziennik(repo, capsys):
    # Kwartalny profil bez odpowiedzi odmawia zapisu, więc zakładamy go z "nie" (wartość 0 w bazie).
    assert _uruchom(repo, *_ZAPISZ_KWARTALNY, "--metoda-kasowa", "nie") == 0
    assert _metoda_kasowa_profilu_1(repo) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "ustaw-metode-kasowa", "--id", "1", "--metoda-kasowa", "tak")

    assert kod == 0
    assert "Zapisano metodę kasową w profilu nr 1: tak." in capsys.readouterr().out
    assert _metoda_kasowa_profilu_1(repo) == 1

    _cfg, conn = _polacz(repo)
    try:
        zdarzenia = conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'profil_podatkowy_metoda_kasowa'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert zdarzenia == 1


def test_ustaw_metode_kasowa_bez_czynnego_vat_odmawia_kodem_1(repo, capsys):
    assert _uruchom(
        repo,
        "podatki", "profil", "zapisz",
        "--od", "2026-01-01",
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "zwolniony",
        "--wylaczenia-art113", "brak",
        "--czestotliwosc-jpk", "miesieczna",
        "--kod-urzedu-skarbowego", "1435",
        "--nazwa-urzedu", "US Test",
        "--adres-urzedu", "ul. Testowa 1",
    ) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "ustaw-metode-kasowa", "--id", "1", "--metoda-kasowa", "tak")

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD: " in wyjscie
    assert "czynnego podatnika VAT" in wyjscie
    # Odmowa nie zostawia śladu: wiersz profilu nadal bez odpowiedzi.
    assert _metoda_kasowa_profilu_1(repo) is None
