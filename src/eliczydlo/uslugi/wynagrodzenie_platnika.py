"""Wynagrodzenie płatnika od zasiłków (DRA V.02) w księgach: jeden predykat dla obu torów.

Kiedy: w dniu złożenia DRA, w której wynagrodzenie potrącono z należnych składek. Przychód
powstaje w dniu otrzymania zapłaty (art. 14 ust. 1i ustawy o PIT, art. 12 ust. 3e CIT), a § 2-3
rozporządzenia MPiPS z 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005) każą je potrącić z należnych
składek w deklaracji za miesiąc wypłaty. Sam zapis pliku nie jest potrąceniem, dlatego ujęcie
idzie przy odnotowaniu złożenia (`klienci.polecenia.odnotuj_zlozenie_dra_rca_kedu`).

Ile: V.02 z pliku, który został złożony (jego SHA-256 sprawdza `uslugi.zlozenia`), a nie z bieżących
danych: po zapisie zasiłki mogły się zmienić, a księguje się to, co poszło do ZUS.

Gdzie: JDG → wpis KPiR kol. 10 (art. 14 ust. 2 pkt 10 lit. c PIT); spółka → dekret Wn 225 / Ma 760.
Tor wybiera `prowadzi_ksiegi_handlowe`, tak jak przy każdym innym dokumencie.

Idempotencja: jeden wiersz `wynagrodzenie_platnika_dra` na DRA (`okres` UNIQUE). Drugie
odnotowanie tej samej DRA nie księguje po raz drugi; inna kwota niż w księdze to odmowa.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from lxml import etree

from eliczydlo.bledy import BazaError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi.dekretacja import KwotyDokumentu
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi.kpir import powod_po_zakonczeniu
from eliczydlo.uslugi.wejscie import operacja

SCHEMAT_DEKRETU = "wynagrodzenie_platnika"
_NAZWA_BLOKU_DRA = "ZUSDRA"


@dataclass(frozen=True)
class WynikZlozeniaDra:
    """Wynik `odnotuj_zlozenie_dra_rca`: id złożenia i zdanie o V.02, takie samo w konsoli, oknie i na stronie.

    Zdanie mówi, gdzie wynagrodzenie trafiło (KPiR, dekret) albo dlaczego nie trafiło (zamknięty
    miesiąc, zero w pliku)."""

    zlozenie_id: int
    zdanie: str


def wynagrodzenie_z_pliku_dra(plik: bytes) -> Decimal:
    """V.02 z pliku DRA płatnika: pole `p2` bloku `V` w `ZUSDRA` (KEDU 5.7).

    Plik bez tego pola to odmowa, a nie zero: zero zna się tylko z bloku, który jest w pliku."""
    wezly = etree.fromstring(plik).xpath(
        f"//*[local-name()='{_NAZWA_BLOKU_DRA}']/*[local-name()='V']/*[local-name()='p2']"
    )
    if len(wezly) != 1 or wezly[0].text is None:
        raise NieprawidloweDaneError(
            "W pliku DRA nie ma pola V.02 (wynagrodzenie płatnika od zasiłków), więc program nie "
            "wie, ile księgować.",
            kod="place.wynagrodzenie_plik",
        )
    return Decimal(wezly[0].text)


def ujmij_po_zlozeniu_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    zlozenie_id: int,
    zlozono: date,
    plik_dra: bytes,
) -> int | None:
    """Księguje V.02 złożonej DRA za `okres` i zwraca id wiersza `wynagrodzenie_platnika_dra`.

    Zwraca `None`, gdy V.02 w złożonym pliku wynosi zero: nie ma czego księgować. Miesiąc
    zamknięty nie blokuje złożenia: wiersz powstaje z `przyczyna_braku`, a ujęcie trzeba
    wpisać ręcznie. Po zakończeniu działalności tak samo: KPiR nie przyjmuje wpisu z tej daty, więc przyczyna zostaje w wierszu. Wynik i odmowy są w jednej transakcji ze złożeniem (`klienci.polecenia`)."""
    kwota = wynagrodzenie_z_pliku_dra(plik_dra)
    if kwota == Decimal("0"):
        return None
    istniejacy = conn.execute(
        "SELECT id, kwota FROM wynagrodzenie_platnika_dra WHERE okres = ?", (okres,)
    ).fetchone()
    if istniejacy is not None:
        if Decimal(istniejacy[1]) != kwota:
            raise NieprawidloweDaneError(
                f"Wynagrodzenie płatnika za DRA {okres} jest już ujęte w księgach kwotą "
                f"{istniejacy[1]} zł, a złożony plik ma {kwota:.2f} zł. Program nie księguje "
                "drugi raz; różnicę trzeba wyjaśnić ręcznie.",
                kod="place.wynagrodzenie_ujete_inaczej",
            )
        return int(istniejacy[0])

    miesiac = zlozono.strftime("%Y-%m")
    opis = f"Wynagrodzenie płatnika za zasiłki (DRA {okres}, potrącone {zlozono:%d.%m.%Y})"
    kpir_wpis_id: int | None = None
    dekret_id: int | None = None
    przyczyna: str | None = None
    with operacja(conn, kontekst), transakcja(conn):
        if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
            przyczyna = (
                f"miesiąc {miesiac} jest zamknięty: wynagrodzenie płatnika za DRA {okres} trzeba "
                "ująć ręcznie"
            )
        elif ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
            wynik = ksiegi_dekretacja.zadekretuj(
                conn,
                wzor=ksiegi_dekretacja.schemat(SCHEMAT_DEKRETU),
                kwoty=KwotyDokumentu(netto=kwota, vat=Decimal("0"), brutto=kwota),
                data_operacji=zlozono,
                data_zaksiegowania=zlozono,
                opis=opis,
            )
            dekret_id = wynik.dekret_id
        else:
            # Koniec działalności ma pierwszeństwo: po nim nie ma już czego wpisywać w ewidencji.
            # Ryczałt nie prowadzi KPiR: przychód zapisuje podatnik w swojej ewidencji, a wpis do KPiR by go zafałszował.
            powod_zakonczenia = powod_po_zakonczeniu(cfg, conn, zlozono)
            if powod_zakonczenia is not None:
                przyczyna = f"{powod_zakonczenia}; wynagrodzenie płatnika za DRA {okres} trzeba ująć ręcznie"
            elif podatki_profil.forma_ryczalt_dnia(conn, zlozono):
                przyczyna = f"ryczałt: wpisz wynagrodzenie płatnika za DRA {okres} w ewidencji przychodów"
            else:
                kpir_wpis_id = kpir_model.zaksieguj_wynagrodzenie_platnika(
                    conn,
                    rok=zlozono.year,
                    miesiac=miesiac,
                    data_zdarzenia=zlozono,
                    numer_dowodu=f"DRA {okres}",
                    opis=opis,
                    kwota=kwota,
                )
        cur = conn.execute(
            "INSERT INTO wynagrodzenie_platnika_dra "
            "(okres, zlozenie_id, kwota, data_zdarzenia, kpir_wpis_id, dekret_id, przyczyna_braku) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                okres,
                zlozenie_id,
                f"{kwota:.2f}",
                zlozono.isoformat(),
                kpir_wpis_id,
                dekret_id,
                przyczyna,
            ),
        )
        wiersz_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="wynagrodzenie_platnika_ujeto",
            encja="wynagrodzenie_platnika_dra",
            dane_po={
                "okres": okres,
                "kwota": f"{kwota:.2f}",
                "kpir_wpis_id": kpir_wpis_id,
                "dekret_id": dekret_id,
                "przyczyna_braku": przyczyna,
            },
        )
    return wiersz_id


def _zdanie_ujecia(conn: sqlite3.Connection, okres: str) -> str:
    """Co z V.02 za `okres` zrobiono: ujęte w KPiR albo dekretem, nieujęte z przyczyną.

    Czyta wiersz `wynagrodzenie_platnika_dra`, a nie wynik `ujmij_po_zlozeniu_dra`, bo ten zwraca
    tylko id: przyczyna zamkniętego miesiąca zostaje w bazie i stąd trafia do zdania."""
    wiersz = conn.execute(
        "SELECT kwota, kpir_wpis_id, dekret_id, przyczyna_braku FROM wynagrodzenie_platnika_dra "
        "WHERE okres = ?",
        (okres,),
    ).fetchone()
    if wiersz is None:
        return "Wynagrodzenie płatnika (V.02) w złożonym pliku wynosi 0 zł: nie ma czego ująć."
    kwota, kpir_wpis_id, dekret_id, przyczyna = wiersz
    if przyczyna is not None:
        return f"Wynagrodzenie płatnika {Decimal(kwota):.2f} zł NIE jest ujęte w księgach: {przyczyna}."
    if kpir_wpis_id is not None:
        return (
            f"Wynagrodzenie płatnika {Decimal(kwota):.2f} zł ujęte w KPiR, kolumna 10 "
            f"(wpis #{kpir_wpis_id})."
        )
    return f"Wynagrodzenie płatnika {Decimal(kwota):.2f} zł ujęte w księgach (dekret #{dekret_id})."


def odnotuj_zlozenie_dra_rca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    zlozono: str,
    identyfikator: str | None,
    oczekiwany_sha256: str,
) -> WynikZlozeniaDra:
    """Odnotowanie złożenia DRA płatnika z osobami zgłoszonymi i ujęcie V.02 w jednej transakcji.

    Ujęcie czyta ten sam plik, którego SHA-256 sprawdziło złożenie, więc księguje się to, co
    poszło do ZUS. Odmowa ujęcia cofa też złożenie: nie zostaje wpis w rejestrze bez księgowania,
    a wołający poprawia dane i odnotowuje ponownie. `oczekiwany_sha256` to skrót z wydruku `zus dra-rca-kedu`:
    konsola, okno i strona mają ten sam warunek, jak w `uslugi.zlozenia.odnotuj`. Zwraca `WynikZlozeniaDra`."""
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, okres)
    with transakcja(conn):
        zlozenie_id = uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal=uslugi_zus.KANAL_ZLOZENIA,
            rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
            zlozono=zlozono,
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
            plik_zlozony=sciezka,
            oczekiwany_sha256=oczekiwany_sha256,
        )
        ujmij_po_zlozeniu_dra(
            cfg,
            conn,
            kontekst=kontekst,
            okres=okres,
            zlozenie_id=zlozenie_id,
            zlozono=date.fromisoformat(zlozono[:10]),
            plik_dra=sciezka.read_bytes(),
        )
    # Import leniwy: eksport potrzebny dopiero wtedy, gdy coś ujęto w księgach.
    from eliczydlo.uslugi.eksport import eksportuj_po_zmianie

    rok = date.fromisoformat(zlozono[:10]).year
    zdanie_eksportu = ""
    if conn.execute(
        "SELECT 1 FROM wynagrodzenie_platnika_dra "
        "WHERE okres = ? AND (kpir_wpis_id IS NOT NULL OR dekret_id IS NOT NULL)",
        (okres,),
    ).fetchone() is not None:
        # Złożenie i ujęcie są już zatwierdzone, więc błąd eksportu nie cofa wpisu: mówi o nim zdanie.
        try:
            eksportuj_po_zmianie(cfg, conn, rok)
        except (OSError, BazaError) as blad:
            zdanie_eksportu = (
                f" Plik eksportu za {rok} NIE powstał: {blad}. Wpis w rejestrze złożeń i w księdze jest "
                f"zapisany. Eksport da się ponowić, dla KPiR poleceniem `kpir eksportuj ksiega --rok {rok}`."
            )
    return WynikZlozeniaDra(
        zlozenie_id=zlozenie_id,
        zdanie=(
            f"Odnotowano złożenie ZUS DRA płatnika za {okres} (wpis #{zlozenie_id} w rejestrze złożeń). "
            + _zdanie_ujecia(conn, okres)
            + zdanie_eksportu
        ),
    )


def oznacz_ujete_recznie(conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str) -> str:
    """Zaznacza, że wynagrodzenie płatnika za DRA `okres`, którego nie ma w księgach (`przyczyna_braku`),
    ujęto ręcznie w księdze. Program niczego nie dopisuje do KPiR: znacznik zamyka pozycję w Skrzynce i trafia do
    dziennika. Odmawia, gdy DRA nie odnotowano, gdy ujęcie już jest w księgach i gdy oznaczono je wcześniej."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, kwota, kpir_wpis_id, dekret_id, ujete_recznie_ts FROM wynagrodzenie_platnika_dra WHERE okres = ?",
            (okres,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma wynagrodzenia płatnika za DRA {okres}: DRA nie została odnotowana.",
                kod="place.wynagrodzenie_brak",
            )
        wiersz_id, kwota, kpir_wpis_id, dekret_id, oznaczono = wiersz
        if kpir_wpis_id is not None or dekret_id is not None:
            raise NieprawidloweDaneError(
                f"Wynagrodzenie płatnika za DRA {okres} jest już ujęte w księgach, więc nie ma czego oznaczać ręcznie.",
                kod="place.wynagrodzenie_ujete_w_ksiegach",
            )
        if oznaczono is not None:
            raise NieprawidloweDaneError(
                f"Wynagrodzenie płatnika za DRA {okres} jest już oznaczone jako ujęte ręcznie ({oznaczono}).",
                kod="place.wynagrodzenie_juz_oznaczone",
            )
        conn.execute(
            "UPDATE wynagrodzenie_platnika_dra SET ujete_recznie_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (wiersz_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="wynagrodzenie_platnika_ujeto_recznie",
            encja="wynagrodzenie_platnika_dra",
            dane_po={"okres": okres, "kwota": kwota},
        )
    return f"Wynagrodzenie płatnika {Decimal(kwota):.2f} zł za DRA {okres} oznaczone jako ujęte ręcznie w księgach."
