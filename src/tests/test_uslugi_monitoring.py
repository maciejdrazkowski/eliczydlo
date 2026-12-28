"""Kalendarz publikacji przepisowych (`uslugi.monitoring`): ostrzeżenia i braki
liczone z rejestru reguł, potwierdzenie przeglądu z wygasaniem w dniu odmowy,
tor księgowy w usłudze i wpięcie pozycji w skrzynkę pracy.

Daty dobrane do stanu rejestru: minimalne wynagrodzenie zna się na 2027 r.
(od 01.01.2027 do 31.12.2027), składka zdrowotna na 2027 r. (od 01.02.2027
do 31.01.2028), limit odliczenia na 2027 r. (od 01.01.2027 do 31.12.2027).
Testy, które dotyczą braku na 2028 r., podstawiają rejestr fixturą
`rejestr_do_konca_2027`: prawdziwy rejestr dostanie kiedyś wartości na 2028 r.
i test zmieniłby wynik bez zmiany kodu. Test grudnia 2026 czyta rejestr
prawdziwy, bo sprawdza właśnie to, co program ma w rejestrze dziś."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.transakcja import aktywna
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import monitoring, skrzynka
from tests.conftest import kontekst_testowy
from tests.test_uslugi_skrzynka import cfg, conn  # noqa: F401 — fikstury `cfg`, `conn`
from tests.test_uslugi_skrzynka_spolka import jdg, spolka  # noqa: F401 — podmioty JDG i spółki

ROZPORZADZENIE_2027 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"
ROZPORZADZENIE_2028 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2028"
OBWIESZCZENIE_2027 = "monitoring:obwieszczenie-kwota-zdrowotna:2027"


def _kontekst():
    return kontekst_testowy("potwierdzenie przeglądu kalendarza")


def _brak(braki, identyfikator):
    """Dokładnie jedna pozycja braku o tym identyfikatorze."""
    (brak,) = [b for b in braki if b.identyfikator == identyfikator]
    return brak


def test_grudzien_2026_rejestr_zna_2027_wiec_nic_nie_czeka(conn, cfg):
    """Rejestr zna wartości na 2027 r. z obwieszczenia M.P. 2026 poz. 1163 i z
    rozporządzenia na 2027 r., więc w dniu kontrolnym kalendarz nie zgłasza
    braku, a obie publikacje są „ok"."""
    dzien = date(2026, 12, 7)

    assert monitoring.braki(conn, cfg=cfg, dzisiaj=dzien) == ()
    assert {s.stan for s in monitoring.stan_kalendarza(conn, cfg=cfg, dzisiaj=dzien)} == {"ok"}


def test_granica_okna_15_wrzesnia_jest_wlaczna(conn, cfg, rejestr_do_konca_2027):
    """15.09.2027 rozporządzenie na 2027 r. jeszcze nie zgłasza braku (rejestr
    zna 2027 r.); 16.09.2027 okno minęło, a rejestr nie zna 2028 r., więc
    pozycja się pojawia jako brak."""
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    assert monitoring.braki(conn, cfg=cfg, dzisiaj=date(2027, 9, 15)) == ()

    brak = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=dzien), ROZPORZADZENIE_2027)

    assert brak.stan == "brak"
    assert brak.rok_graniczny == 2027
    assert brak.termin_odmowy == date(2028, 1, 1)
    assert "od 01.01.2028" in monitoring.zdanie_braku(brak, dzien)
    assert "art. 2 ust. 5" in monitoring.zdanie_braku(brak, dzien)


def test_naprawa_braku_nie_odsyla_do_pliku_programu(conn, cfg, rejestr_do_konca_2027):
    """Pozycja w karcie ma mówić użytkownikowi, co zrobić, a nie wskazywać plik kodu.
    Ręcznie: termin odmowy to 1.01.2028. 16.09.2027 jest przed nim, więc zdanie niesie
    też potwierdzenie przeglądu; 1.01.2028 jest po nim, więc zostaje sama aktualizacja.
    W obu wariantach nie ma „.py”.

    MUTACJA-DOWOD: powrót do „podatki/rejestr_regul.py” czerwieni test przez „.py”."""
    rejestr_do_konca_2027()
    przed = date(2027, 9, 16)
    brak = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=przed), ROZPORZADZENIE_2027)

    assert "Zaktualizuj" in monitoring.naprawa_braku(brak, przed)
    assert ".py" not in monitoring.naprawa_braku(brak, przed)
    assert "monitoring potwierdz" in monitoring.naprawa_braku(brak, przed)

    po_terminie = date(2028, 1, 1)
    assert "Zaktualizuj" in monitoring.naprawa_braku(brak, po_terminie)
    assert ".py" not in monitoring.naprawa_braku(brak, po_terminie)
    assert "monitoring potwierdz" not in monitoring.naprawa_braku(brak, po_terminie)


def test_obwieszczenie_ostrzega_od_1_grudnia_a_odmawia_od_1_stycznia(conn, cfg, rejestr_do_konca_2027):
    """Obwieszczenie na 2028 r.: przed 1 grudnia 2027 pozycji nie ma, od 1 grudnia
    jest ostrzeżenie, bo okno jeszcze trwa do 31.12, a 1 stycznia 2028 program
    już odmawia i zdanie mówi to w czasie przeszłym."""
    rejestr_do_konca_2027()

    assert OBWIESZCZENIE_2027 not in {
        b.identyfikator for b in monitoring.braki(conn, cfg=cfg, dzisiaj=date(2027, 11, 30))
    }

    grudzien = date(2027, 12, 1)
    ostrzezenie = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=grudzien), OBWIESZCZENIE_2027)

    assert ostrzezenie.stan == "ostrzezenie"
    assert ostrzezenie.termin_odmowy == date(2028, 1, 1)
    zdanie = monitoring.zdanie_braku(ostrzezenie, grudzien)
    assert "trwa do 31.12.2027" in zdanie
    assert "program odmówi" in zdanie
    assert "od 01.01.2028" in zdanie

    ostatni_dzien_okna = date(2027, 12, 31)
    assert _brak(
        monitoring.braki(conn, cfg=cfg, dzisiaj=ostatni_dzien_okna), OBWIESZCZENIE_2027
    ).stan == "ostrzezenie"

    styczen = date(2028, 1, 1)
    brak = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=styczen), OBWIESZCZENIE_2027)

    assert brak.stan == "brak"
    zdanie_stycznia = monitoring.zdanie_braku(brak, styczen)
    assert "program już odmawia" in zdanie_stycznia
    assert "odmówi" not in zdanie_stycznia


def test_kazdy_klucz_ma_wlasny_dzien_odmowy(conn, cfg, rejestr_do_konca_2027):
    """Każdy klucz publikacji sprawdzany jest w swój dzień odmowy. Minimalne
    wynagrodzenie zna się do 15.01.2028 (test skraca regułę), więc w dniu 1.01
    jest znane i nie wchodzi na listę. Podstawa i minimum składki zdrowotnej
    znają się do 31.01.2028, więc 1.02 wypadają i wchodzą na listę. Gdyby
    znajomość sprawdzano jednego dnia dla wszystkich kluczy, lista gubiłaby
    albo dokładała klucze."""
    rejestr_do_konca_2027(minimalne_do=date(2028, 1, 15))

    brak = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=date(2027, 9, 16)), ROZPORZADZENIE_2027)

    assert {k.klucz: k.odmowa for k in brak.brakujace} == {
        "podstawa_minimalna_skladki_zdrowotnej": date(2028, 2, 1),
        "skladka_zdrowotna_minimum": date(2028, 2, 1),
    }


def test_potwierdzenie_zamyka_pozycje_i_zostawia_slad_w_dzienniku(conn, cfg, rejestr_do_konca_2027):
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    wiersz_id = monitoring.potwierdz(conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=dzien, kontekst=_kontekst())

    assert ROZPORZADZENIE_2027 not in {b.identyfikator for b in monitoring.braki(conn, cfg=cfg, dzisiaj=dzien)}
    stan = {s.identyfikator: s for s in monitoring.stan_kalendarza(conn, cfg=cfg, dzisiaj=dzien)}
    assert stan[ROZPORZADZENIE_2027].stan == "potwierdzony"
    wpisy = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = ?",
        (monitoring.OPERACJA_POTWIERDZENIA,),
    ).fetchall()
    assert [w[0] for w in wpisy] == [wiersz_id]


def test_potwierdzenie_wygasa_w_dniu_odmowy(conn, cfg, rejestr_do_konca_2027):
    """Potwierdzenie ucisza pozycję do dnia odmowy (D1). 1 stycznia 2028 program
    już odmawia, więc pozycja wraca, a ponowne potwierdzenie jest odmową: ślad
    pierwszego przeglądu został, a od tej chwili liczy się tylko reguła."""
    rejestr_do_konca_2027()
    monitoring.potwierdz(
        conn, OBWIESZCZENIE_2027, cfg=cfg, dzisiaj=date(2027, 12, 1), kontekst=_kontekst()
    )

    assert OBWIESZCZENIE_2027 not in {
        b.identyfikator for b in monitoring.braki(conn, cfg=cfg, dzisiaj=date(2027, 12, 31))
    }

    styczen = date(2028, 1, 1)
    wraca = _brak(monitoring.braki(conn, cfg=cfg, dzisiaj=styczen), OBWIESZCZENIE_2027)
    assert wraca.stan == "brak"
    assert "program już odmawia" in monitoring.zdanie_braku(wraca, styczen)
    assert "monitoring potwierdz" not in monitoring.naprawa_braku(wraca, styczen)

    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(
            conn, OBWIESZCZENIE_2027, cfg=cfg, dzisiaj=styczen, kontekst=_kontekst()
        )
    assert blad.value.kod == "monitoring.pozycja_nieaktualna"


def test_drugie_potwierdzenie_i_rok_bez_okna_odmawiaja(conn, cfg, rejestr_do_konca_2027):
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=dzien, kontekst=_kontekst())

    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=dzien, kontekst=_kontekst())
    assert blad.value.kod == "monitoring.pozycja_nieaktualna"

    with pytest.raises(NieprawidloweDaneError):
        monitoring.potwierdz(
            conn,
            "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2016",
            cfg=cfg,
            dzisiaj=dzien,
            kontekst=_kontekst(),
        )


def test_potwierdzenie_roku_znanego_rejestrowi_odmawia(conn, cfg):
    """Obwieszczenie za 2026 r. w grudniu 2026 r. jest w stanie „ok": rejestr
    zna wartość na 2026 r. Taki rok nie jest pozycją skrzynki, więc jego
    potwierdzenie odmawia i nie zostawia ani wiersza, ani śladu w dzienniku."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(
            conn,
            "monitoring:obwieszczenie-kwota-zdrowotna:2025",
            cfg=cfg,
            dzisiaj=date(2026, 12, 7),
            kontekst=_kontekst(),
        )

    assert blad.value.kod == "monitoring.pozycja_nieaktualna"
    assert conn.execute("SELECT count(*) FROM monitoring_potwierdzenia").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (monitoring.OPERACJA_POTWIERDZENIA,),
        ).fetchone()[0]
        == 0
    )


def test_stan_liczy_sie_w_transakcji_zapisu(conn, cfg, monkeypatch, rejestr_do_konca_2027):
    """Stan kalendarza liczony jest wewnątrz transakcji zapisu. Odczyt przed
    `BEGIN IMMEDIATE` pozwalał równoległemu potwierdzeniu wyprzedzić INSERT,
    a wtedy odmowa domenowa zamieniała się w `IntegrityError`."""
    rejestr_do_konca_2027()
    oryginalny = monitoring.stan_kalendarza
    w_transakcji: list[bool] = []

    def sprawdzajacy(conn_, *, cfg, dzisiaj):
        w_transakcji.append(aktywna(conn_))
        return oryginalny(conn_, cfg=cfg, dzisiaj=dzisiaj)

    monkeypatch.setattr(monitoring, "stan_kalendarza", sprawdzajacy)

    monitoring.potwierdz(
        conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=date(2027, 9, 16), kontekst=_kontekst()
    )

    assert w_transakcji == [True]


def test_potwierdzenie_nie_usypia_roku_nastepnego(conn, cfg, rejestr_do_konca_2027):
    """Potwierdzenie roku 2027 nie ucisza tego samego rozporządzenia na 2028 r.:
    kolejny rok ma własny identyfikator i wraca jako brak."""
    rejestr_do_konca_2027()
    monitoring.potwierdz(
        conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=date(2027, 9, 16), kontekst=_kontekst()
    )

    identyfikatory = {
        b.identyfikator for b in monitoring.braki(conn, cfg=cfg, dzisiaj=date(2028, 9, 16))
    }

    assert ROZPORZADZENIE_2028 in identyfikatory
    assert ROZPORZADZENIE_2027 not in identyfikatory


def test_jdg_dostaje_pozycje_kalendarza_w_dniu_kontrolnym(jdg, rejestr_do_konca_2027):
    """Kontrola dla testu spółki: 16.09.2027 u JDG rozporządzenie na 2028 r.
    jest brakiem. Bez tej kontroli pusty wynik spółki nie dowodziłby bramki toru."""
    rejestr_do_konca_2027()

    brak = _brak(monitoring.braki(jdg.conn, cfg=jdg.cfg, dzisiaj=date(2027, 9, 16)), ROZPORZADZENIE_2027)

    assert brak.stan == "brak"


def test_spolka_dostaje_publikacje_czytana_przez_place(spolka, rejestr_do_konca_2027):
    """Lista płac spółki czyta minimalne wynagrodzenie (wspólny tor), więc rozporządzenie jest w jej
    kalendarzu. Obwieszczenie o kwocie zdrowotnej dotyczy osoby fizycznej i spółki nie obejmuje.
    Data jak w teście JDG: 16.09.2027 brak na 2028 r., odmowa od 01.01.2028, a treść pozycji mówi
    też o liście płac. Przed poprawką spółka miała pusty stan i pustą skrzynkę dla tej publikacji."""
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    stan = monitoring.stan_kalendarza(spolka.conn, cfg=spolka.cfg, dzisiaj=dzien)
    assert {s.identyfikator for s in stan} == {ROZPORZADZENIE_2027}
    brak = _brak(monitoring.braki(spolka.conn, cfg=spolka.cfg, dzisiaj=dzien), ROZPORZADZENIE_2027)
    assert brak.stan == "brak"
    assert brak.termin_odmowy == date(2028, 1, 1)
    assert [k.klucz for k in brak.brakujace] == [rejestr_regul.MINIMALNE_WYNAGRODZENIE]
    assert brak.brakujace[0].co == "progu odsetek za zwłokę w ZUS oraz liczenia list płac"
    assert any(
        wiersz.startswith("Spółka: w kalendarzu tylko publikacje")
        for wiersz in monitoring.raport_kalendarza(spolka.conn, cfg=spolka.cfg, dzisiaj=dzien)
    )
    pozycje = skrzynka.skrzynka_pracy(spolka.cfg, spolka.conn, dzisiaj=dzien).pozycje
    assert ROZPORZADZENIE_2027 in {p.identyfikator for p in pozycje}

    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(
            spolka.conn, OBWIESZCZENIE_2027, cfg=spolka.cfg, dzisiaj=dzien,
            kontekst=kontekst_testowy("potwierdzenie przeglądu kalendarza", nip=spolka.nip),
        )
    assert blad.value.kod == "monitoring.pozycja_nieaktualna"

    monitoring.potwierdz(
        spolka.conn, ROZPORZADZENIE_2027, cfg=spolka.cfg, dzisiaj=dzien,
        kontekst=kontekst_testowy("potwierdzenie przeglądu kalendarza", nip=spolka.nip),
    )
    assert spolka.conn.execute("SELECT count(*) FROM monitoring_potwierdzenia").fetchone()[0] == 1


def test_klucze_wspolne_kalendarza_to_klucze_listy_plac():
    """Klucz oznaczony jako wspólny musi być w zbiorze, który skrzynka uznaje za wspólny (czyta go
    lista płac obu form). Inaczej spółka dostałaby pozycję, której płace nie czytają, albo
    brakowałoby pozycji, którą płace czytają. Płace czytają z kalendarza tylko minimalne wynagrodzenie
    (`place/obliczenia.py`, `uslugi/place.py`)."""
    wspolne = {k.klucz for pub in monitoring.KALENDARZ for k in pub.klucze if k.wspolny}

    assert wspolne == {rejestr_regul.MINIMALNE_WYNAGRODZENIE}
    assert wspolne <= skrzynka._KLUCZE_WSPOLNE


def test_skrzynka_pokazuje_pozycje_kalendarza_z_terminem_odmowy(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje
    (pozycja,) = [p for p in pozycje if p.identyfikator == ROZPORZADZENIE_2027]

    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2028, 1, 1)
    assert pozycja.cel_nawigacji == ""


def test_ostrzezenie_z_grudnia_widac_w_skrzynce_z_tytulem_ostrzezenia(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    rejestr_do_konca_2027()
    dzien = date(2027, 12, 1)

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje
    (pozycja,) = [p for p in pozycje if p.identyfikator == OBWIESZCZENIE_2027]

    assert pozycja.tytul.startswith("Ostrzeżenie:")
    assert pozycja.termin == date(2028, 1, 1)


def test_potwierdzona_pozycja_znika_ze_skrzynki(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=dzien, kontekst=_kontekst())

    skrzynka_dzis = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)

    assert ROZPORZADZENIE_2027 not in {p.identyfikator for p in skrzynka_dzis.pozycje}
    assert all(nazwa != "Kalendarz publikacji" for nazwa, _ in skrzynka_dzis.bledy_zrodel)


def test_potwierdzenie_kalendarza_nie_zdejmuje_stawek_nastepnego_roku(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    """Dwa alarmy o tej samej dziurze to dwa zdarzenia: kalendarz pilnuje
    publikacji, karta roku pilnuje stawek. Przejrzenie publikacji nie zdejmuje
    karty roku 2028, bo program dalej nie zna stawek na ten rok."""
    rejestr_do_konca_2027()
    dzien = date(2027, 12, 15)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, cfg=cfg, dzisiaj=dzien, kontekst=_kontekst())

    identyfikatory = {p.identyfikator for p in skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje}

    assert ROZPORZADZENIE_2027 not in identyfikatory
    assert "stawki:2028" in identyfikatory
