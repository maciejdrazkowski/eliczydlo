"""Testy rejestru złożeń dokumentów do urzędów (migracja 0038).

Sedno tego modułu to rozróżnienie, którego reszta programu dotąd nie
miała: **zapłata to nie złożenie**. Wpłata za lipiec 2026 była
w bazie, deklaracji DRA za lipiec nie było, i program nie potrafił
tego pokazać.

Testy celują w cztery miejsca, gdzie rejestr może skłamać:

* wpis odrzucony udający złożenie — obowiązek trwa, `czy_zlozono`
  musi zwrócić fałsz;
* wpis o źródle `program` dla kanału, którego program nie obsługuje —
  kolumna `zrodlo` ma odróżniać wysyłkę od odhaczenia;
* nierozstrzygnięta próba KSeF w zestawieniu — próba bez wyniku nie
  dowodzi niczego (ten sam argument co migracja 0014);
* okres 'YYYY-MM' kontra dokument bezokresowy — VAT-R okresu nie ma
  i wymuszanie go wpisywałoby wartość, której na dokumencie nie ma.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.zlozenia import model


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_migracja_tworzy_tabele_i_widok(conn: sqlite3.Connection) -> None:
    nazwy = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE name IN "
            "('zlozenie', 'v_zlozenie', 'trg_zlozenie_entity_id')"
        ).fetchall()
    }
    assert nazwy == {"zlozenie", "v_zlozenie", "trg_zlozenie_entity_id"}


def test_zapisuje_dra_i_oddaje_ja_w_liscie(conn: sqlite3.Connection) -> None:
    id_wpisu = model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-08",
        identyfikator="01 08-2026",
        kwota="432.54",
        zlozono="2026-09-01 11:03",
        status="przyjete",
        zrodlo="recznie",
        uwagi="ePłatnik, status weryfikacji OK",
    )
    assert id_wpisu > 0

    wpisy = model.lista(conn, kanal="zus_dra")
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert wpis.identyfikator == "01 08-2026"
    assert wpis.kwota == "432.54"
    # Godzina zostaje: obcięcie do samej daty gubiłoby część dowodu.
    assert wpis.zlozono == "2026-09-01 11:03"
    assert wpis.zrodlo == "recznie"


def test_odrzucone_nie_liczy_sie_jako_zlozenie(conn: sqlite3.Connection) -> None:
    model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-07",
        zlozono="2026-08-31",
        status="odrzucone",
    )
    assert not model.czy_zlozono(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-07"
    )

    model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-07",
        zlozono="2026-08-31 13:14",
        status="przyjete",
    )
    assert model.czy_zlozono(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-07"
    )


def test_vat_z_z_okresem_to_odmowa_bez_wiersza(conn: sqlite3.Connection) -> None:
    # VAT-Z nie ma okresu: wpis z miesiącem wpisałby wartość, której na dokumencie nie ma (C119#4).
    with pytest.raises(NieprawidloweDaneError, match="VAT-Z jest dokumentem bezokresowym") as blad:
        model.zapisz(
            conn,
            kanal="inny",
            rodzaj="VAT-Z",
            zlozono="2027-01-05",
            okres="2027-01",
        )
    assert blad.value.kod == "zlozenia.zle_dane"
    assert conn.execute("SELECT count(*) FROM zlozenie").fetchone()[0] == 0


def test_dra_za_rok_odmawia_zapisu(conn: sqlite3.Connection) -> None:
    """Pomyłka `--kanal zus_dra --rodzaj "ZUS DRA" --okres 2026` nie wchodzi do rejestru: DRA składa się za
    miesiąc, a wpis z okresem rocznym blokowałby każdą zmianę umowy i stopy z błędem o formacie okresu."""
    with pytest.raises(NieprawidloweDaneError, match="składa się za miesiąc") as blad:
        model.zapisz(
            conn,
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres="2026",
            zlozono="2027-01-20",
            status="przyjete",
        )
    assert blad.value.kod == "zlozenia.zle_dane"
    assert model.lista(conn, kanal="zus_dra") == ()


def test_dokument_bezokresowy_nie_wymaga_okresu(conn: sqlite3.Connection) -> None:
    model.zapisz(
        conn,
        kanal="ceidg",
        rodzaj="CEIDG-1",
        identyfikator="20260831_183932_0_289249",
        zlozono="2026-08-31",
    )
    wpisy = model.lista(conn, kanal="ceidg")
    assert len(wpisy) == 1
    assert wpisy[0].okres is None


def test_rok_jest_poprawnym_okresem(conn: sqlite3.Connection) -> None:
    model.zapisz(
        conn,
        kanal="edeklaracje",
        rodzaj="PIT-36L",
        okres="2026",
        zlozono="2027-04-28",
    )
    assert model.lista(conn, okres="2026")[0].rodzaj == "PIT-36L"


@pytest.mark.parametrize(
    "zly_okres", ["2026-13", "2026-00", "26-08", "2026-8", "sierpien"]
)
def test_odmawia_okresu_nie_bedacego_miesiacem_ani_rokiem(
    conn: sqlite3.Connection, zly_okres: str
) -> None:
    with pytest.raises(NieprawidloweDaneError, match="nie jest ani miesiącem"):
        model.zapisz(
            conn,
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres=zly_okres,
            zlozono="2026-09-01",
        )


@pytest.mark.parametrize("zla_data", ["01.09.2026", "2026-09", "", "wczoraj"])
def test_odmawia_daty_zlozenia_spoza_formatu(
    conn: sqlite3.Connection, zla_data: str
) -> None:
    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM-DD"):
        model.zapisz(
            conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-08", zlozono=zla_data
        )


def test_dra_bez_okresu_odmawia_zapisu(conn: sqlite3.Connection) -> None:
    """Wpis DRA bez okresu nie zamyka żadnego obowiązku: predykat złożenia szuka po `okres = ?`,
    więc taki wiersz byłby martwy. Odmowa ma kod zlozenia.zle_dane i nie zostawia wiersza."""
    with pytest.raises(NieprawidloweDaneError, match="składa się za miesiąc") as blad:
        model.zapisz(
            conn,
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres=None,
            zlozono="2026-09-01",
        )
    assert blad.value.kod == "zlozenia.zle_dane"
    assert conn.execute("SELECT count(*) FROM zlozenie").fetchone()[0] == 0


def test_jpk_v7m_bez_okresu_odmawia_zapisu(conn: sqlite3.Connection) -> None:
    """JPK_V7M składa się za miesiąc, więc złożenie bez okresu nie wskazuje, za który miesiąc jest."""
    with pytest.raises(NieprawidloweDaneError, match="składa się za miesiąc") as blad:
        model.zapisz(
            conn,
            kanal="inny",
            rodzaj="JPK_V7M",
            okres=None,
            zlozono="2026-11-25",
            status="przyjete",
        )
    assert blad.value.kod == "zlozenia.zle_dane"
    assert conn.execute("SELECT count(*) FROM zlozenie").fetchone()[0] == 0


def test_odmawia_nieznanego_kanalu_i_statusu(conn: sqlite3.Connection) -> None:
    with pytest.raises(NieprawidloweDaneError, match="kanal"):
        model.zapisz(conn, kanal="ksef", rodzaj="X", zlozono="2026-09-01")
    with pytest.raises(NieprawidloweDaneError, match="status"):
        model.zapisz(
            conn,
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            zlozono="2026-09-01",
            status="wyslany",
        )


_SHA_A = "a" * 64
_SHA_B = "b" * 64


def _zlozenie_dra(conn: sqlite3.Connection, zlozono: str, sha: str) -> None:
    model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2027-04",
        identyfikator="01 04-2027",
        zlozono=zlozono,
        status="przyjete",
        zrodlo="recznie",
        sha256_pliku=sha,
    )


def test_sha_ostatniego_zlozenia_bez_godziny_z_tego_samego_dnia_to_brak_skrotu(conn: sqlite3.Connection) -> None:
    """Dwa złożenia tego samego dnia: jedno z godziną (plik A), drugie bez godziny (plik B). Nie wiadomo, które
    poszło ostatnie, więc skrót jest nieznany (None). Przed poprawką porównanie napisów wybrało plik A, bo
    "2027-04-30 10:00" jest napisowo większe od "2027-04-30"."""
    _zlozenie_dra(conn, "2027-04-30 10:00", _SHA_A)
    _zlozenie_dra(conn, "2027-04-30", _SHA_B)

    assert model.sha256_ostatniego_zlozenia(conn, model.WARUNEK_DRA, "2027-04") is None


def test_sha_ostatniego_zlozenia_z_godzinami_bierze_pozniejsze_z_dnia(conn: sqlite3.Connection) -> None:
    """Oba złożenia mają godzinę: liczy się późniejsze (11:00, plik B), także gdy wpisano je w odwrotnej
    kolejności. Ta gałąź poprawki też przechodzi przed poprawką; test pilnuje, że nowa reguła jej nie psuje."""
    _zlozenie_dra(conn, "2027-04-30 11:00", _SHA_B)
    _zlozenie_dra(conn, "2027-04-30 10:00", _SHA_A)

    assert model.sha256_ostatniego_zlozenia(conn, model.WARUNEK_DRA, "2027-04") == _SHA_B


def test_zestawienie_laczy_zus_z_torem_jpk(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, ?, '0', '0', '0', '0', '0', '0')",
        ("2026-08", "dane/eksport/jpk-2026-08.xml"),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, "
        "status, numer_referencyjny, wyslano_ts) "
        "VALUES (?, 'token_eus', 'prod', 'przetworzone', 'REF-1', ?)",
        ("2026-08", "2026-09-25 09:00"),
    )
    model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-08",
        zlozono="2026-09-01 11:03",
        status="przyjete",
    )

    pozycje = model.zestawienie(conn, okres="2026-08")
    kanaly = {p.kanal for p in pozycje}
    assert kanaly == {"zus_dra", "jpk_v7m"}

    jpk = next(p for p in pozycje if p.kanal == "jpk_v7m")
    # Widok tłumaczy słownik statusów JPK na wspólny słownik rejestru.
    assert jpk.status == "przyjete"
    assert jpk.zrodlo == "program"

    zus = next(p for p in pozycje if p.kanal == "zus_dra")
    assert zus.zrodlo == "recznie"


def test_zestawienie_pomija_nierozstrzygnieta_probe_ksef(
    conn: sqlite3.Connection,
) -> None:
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku) "
        "VALUES ('FS/1/2026', 2026, 1)"
    )
    faktura_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy"
    ).fetchone()[0]
    # Próba otwarta: brak `zakonczono_ts`. Nie wolno jej uznać za
    # złożenie ani za brak złożenia — widok po prostu jej nie pokazuje.
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) "
        "VALUES (?, 'prod')",
        (faktura_id,),
    )

    assert model.zestawienie(conn) == ()

    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = ?, wynik = 'przyjeta', "
        "nr_ksef = 'KSEF-1'",
        ("2026-08-10 12:00",),
    )
    pozycje = model.zestawienie(conn)
    assert len(pozycje) == 1
    assert pozycje[0].kanal == "ksef"
    assert pozycje[0].identyfikator == "KSEF-1"


def test_entity_id_uzupelnia_sie_z_podmiotu(
    conn: sqlite3.Connection,
) -> None:
    from tests.conftest import oznacz_podmiot

    oznacz_podmiot(conn)
    model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-08",
        zlozono="2026-09-01",
    )
    entity_id = conn.execute("SELECT entity_id FROM zlozenie").fetchone()[0]
    assert entity_id != ""


@pytest.mark.parametrize("rodzaj", ["PIT-36L", "pit-36l", "PIT 36L", "PIT-11", "PIT-8AR", "IFT-1R"])
@pytest.mark.parametrize("zly_okres", ["2027-04", None])
def test_dokument_roczny_wymaga_okresu_rrrr(
    conn: sqlite3.Connection, rodzaj: str, zly_okres: str | None
) -> None:
    with pytest.raises(NieprawidloweDaneError, match="wymaga okresu RRRR"):
        model.zapisz(
            conn,
            kanal="inny",
            rodzaj=rodzaj,
            okres=zly_okres,
            zlozono="2027-04-20",
        )
    assert model.lista(conn) == ()


def test_kanal_jpk_v7k_zapisuje_sie_i_liczy_w_predykacie(conn: sqlite3.Connection) -> None:
    """Kanał `jpk_v7k` (migracja 0081) ma wartość zgodną z gałęzą widoku
    `v_zlozenie` dla wysyłek programu (migracja 0057), więc predykat
    `WARUNEK_JPK_V7K` (`kanal = 'jpk_v7k' OR rodzaj = 'JPK_V7K'`) czyta
    ręcznie odnotowane złożenie kwartalnego JPK_V7K tak samo jak wysyłkę
    programu — po kanale, nie tylko po rodzaju."""
    model.zapisz(
        conn,
        kanal="jpk_v7k",
        rodzaj="JPK_V7K",
        okres="2026-09",
        zlozono="2026-10-27",
    )
    wpis = model.lista(conn, kanal="jpk_v7k")[0]
    assert wpis.rodzaj == "JPK_V7K" and wpis.okres == "2026-09"
    assert model.czy_zlozono(conn, kanal="jpk_v7k", rodzaj="JPK_V7K", okres="2026-09")
    assert model.zlozono_warunkiem(conn, model.WARUNEK_JPK_V7K, "2026-09")


def test_odmawia_kanalu_jpk_v7m_ktory_kanal_w_rejestrze_nie_istnieje(
    conn: sqlite3.Connection,
) -> None:
    """Kanał dodaje tylko kwartalny tor: miesięczny JPK_V7M odnotowuje się
    o kanale 'inny' (predykat `WARUNEK_JPK` czyta go po rodzaju), więc
    'jpk_v7m' pozostaje kanałem wyłącznie widoku wysyłek programu."""
    with pytest.raises(NieprawidloweDaneError, match="kanal"):
        model.czy_zlozono(conn, kanal="jpk_v7m", rodzaj="JPK_V7M", okres="2026-08")
    with pytest.raises(NieprawidloweDaneError, match="kanal"):
        model.zapisz(
            conn,
            kanal="jpk_v7m",
            rodzaj="JPK_V7M",
            okres="2026-08",
            zlozono="2026-09-25",
        )
    assert model.lista(conn) == ()


@pytest.mark.parametrize(
    ("rodzaj", "zly_okres", "komunikat"),
    [
        ("IFT-1R", None, "wymaga okresu RRRR,"),
        ("IFT-1R", "2026-06", "wymaga okresu RRRR,"),
        ("IFT-2R", None, "wymaga okresu RRRR-MM"),
        ("IFT-2R", "2026", "wymaga okresu RRRR-MM"),
    ],
)
def test_ift_odmawia_okresu_bez_kształtu_skrzynki(
    conn: sqlite3.Connection, rodzaj: str, zly_okres: str | None, komunikat: str
) -> None:
    """IFT-1R za rok (`RRRR`), IFT-2R za miesiąc końca okresu obrotowego (`RRRR-MM`). Skrzynka i warunek czytają ten
    sam kształt: wpis z innym okresem nie zamknąłby żadnej pozycji, a przy samym roku IFT-2R zamknąłby oba okresy
    zaczynające się w tym roku."""
    with pytest.raises(NieprawidloweDaneError, match=komunikat):
        model.zapisz(
            conn,
            kanal="inny",
            rodzaj=rodzaj,
            okres=zly_okres,
            zlozono="2027-03-19",
        )
    assert model.lista(conn) == ()


def test_ift2r_zamyka_okres_po_miesiacu_jego_konca(conn: sqlite3.Connection) -> None:
    model.zapisz(conn, kanal="inny", rodzaj="IFT-2R", okres="2026-06", zlozono="2026-09-20")

    assert model.zlozono_warunkiem(conn, model.WARUNEK_IFT2R, "2026-06")
    assert not model.zlozono_warunkiem(conn, model.WARUNEK_IFT2R, "2026-12")


def test_wpisy_ift_w_starym_ksztalcie_sa_liczone(conn: sqlite3.Connection) -> None:
    """Wpisy zapisane przed regułą okresu (IFT-2R z rokiem, IFT-1R bez okresu) `zapisz` dziś odrzuca, więc test wstawia je
    wprost. IFT-1R bez okresu zostaje w liczniku. IFT-2R z rokiem 2026 nie: poprawny IFT-2R za 2026-12 złożono tego samego
    dnia, więc go zastępuje i pozycja ma znikać (przed poprawką licznik dawał 2)."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'IFT-2R', '2026', '2027-03-19', 'przyjete', 'recznie')"
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'IFT-1R', NULL, '2027-02-20', 'przyjete', 'recznie')"
    )
    model.zapisz(conn, kanal="inny", rodzaj="IFT-2R", okres="2026-12", zlozono="2027-03-19")

    assert model.wpisy_ift_zlego_okresu(conn) == 1


def test_ift_w_starym_ksztalcie_znika_po_poprawnym_odnotowaniu_za_ten_sam_rok(conn: sqlite3.Connection) -> None:
    """Stary IFT-2R z rokiem 2026 (złożony 19.03.2027) i poprawny IFT-2R za 2026-12 (złożony 20.03.2027). Licznik
    dla samego starego wpisu wynosi 1, dla starego i poprawnego 0. Poprawny za inny rok (2027-06) nie zdejmuje starego z 2026."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'IFT-2R', '2026', '2027-03-19', 'przyjete', 'recznie')"
    )
    assert model.wpisy_ift_zlego_okresu(conn) == 1

    model.zapisz(conn, kanal="inny", rodzaj="IFT-2R", okres="2026-12", zlozono="2027-03-20")
    assert model.wpisy_ift_zlego_okresu(conn) == 0

    model.zapisz(conn, kanal="inny", rodzaj="IFT-2R", okres="2027-06", zlozono="2027-03-21")
    assert model.wpisy_ift_zlego_okresu(conn) == 0


def test_ift_w_starym_ksztalcie_poprawny_za_inny_rok_nie_zdejmuje_starego(conn: sqlite3.Connection) -> None:
    """Stary IFT-2R z rokiem 2026 zostaje w liczniku, gdy jedyny poprawny wpis IFT-2R jest za 2027-06: rok musi się zgadzać."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'IFT-2R', '2026', '2027-03-19', 'przyjete', 'recznie')"
    )
    model.zapisz(conn, kanal="inny", rodzaj="IFT-2R", okres="2027-06", zlozono="2027-07-01")

    assert model.wpisy_ift_zlego_okresu(conn) == 1
