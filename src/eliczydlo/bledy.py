"""Klasy błędów programu: jedna baza, jedna klasa na dziedzinę.

`BladProgramuError` niesie dwie rzeczy: treść po polsku dla człowieka
(`str(wyjątku)`, bez zmiany wobec poprzednich klas-zdań) i stały kod
powodu w polu `kod` (np. `kpir.miesiac_zamkniety`), po którym testy,
okno i kodek okna zdalnego rozpoznają odmowę bez zależności od nazwy
klasy. Każda dziedzina ma najwyżej jedną klasę; osobną klasę ma tylko
to, co niesie pola czytane w kodzie produkcyjnym.

Kodek okna zdalnego (`klienci/zdalne_kodek.py`) przenosi za łączem
klasę dziedziny razem z polem `kod`, więc okno i serwer mogą mieć
różne zestawy klas-zdań bez rozejścia w rozpoznawaniu odmów.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.dokumenty.model import Dokument


class BladProgramuError(RuntimeError):
    """Odmowa programu: treść po polsku dla człowieka, kod powodu w polu `kod`."""

    kod: str = ""

    def __init__(self, *args: object, kod: str = "") -> None:
        super().__init__(*args)
        if kod:
            self.kod = kod


class NieprawidloweDaneError(BladProgramuError, ValueError):
    """Złe dane użytkownika, formularza, importu albo danych do deklaracji.

    ValueError zostaje drugim korzeniem wprost, żeby każdy dziś istniejący
    `except ValueError` wokół parsowania łapał dalej dokładnie ten sam
    zbiór sytuacji."""


class BladFormularzaFakturyError(NieprawidloweDaneError):
    """Napis z formularza nie jest poprawnym polem faktury.

    `pole` nazywa pole po polsku, `komunikat` mówi, co jest nie tak, a
    `pozycja` (od 1) wskazuje wiersz pozycji albo jest `None` dla pola
    nagłówka. Klient, który pokazuje wiersz i ma własną etykietę wiersza
    (np. `--pozycja ...` w wierszu poleceń), składa swoje zdanie z
    `komunikat`."""

    kod = "formularz_faktury.zle_pole"

    def __init__(self, pole: str, komunikat: str, *, pozycja: int | None = None) -> None:
        self.pole = pole
        self.komunikat = komunikat
        self.pozycja = pozycja
        gdzie = f"Pozycja {pozycja}, pole „{pole}”" if pozycja is not None else f"Pole „{pole}”"
        super().__init__(f"{gdzie}: {komunikat}")


class KonfiguracjaError(BladProgramuError):
    """Config.toml, ustawienia środowiska, forma prawna podmiotu,
    konfiguracja sesji, strony, workera i proxy."""


class BazaError(BladProgramuError):
    """Plik bazy, migracje, podmiot bazy, transakcje i savepointy."""


class BackupError(BladProgramuError):
    """Kopie zapasowe i ich cele: rclone niedostępny, remote crypt
    nieskonfigurowany, albo `rclone cryptcheck` wykrył niezgodność."""


class SekretyError(BladProgramuError):
    """Sekret nieczytelny albo niepoprawny (nie: sekret nieobecny — to
    zwykły `None`, wołający decyduje, czy to błąd)."""


class KpirError(BladProgramuError):
    """Księga KPiR: remanenty, zamknięcia miesięcy i roku, środki trwałe
    w KPiR."""


class KsiegiError(BladProgramuError):
    """Księgi handlowe: dekrety, okresy, plan kont, rozrachunki,
    sprawozdanie, zamknięcie."""


class RozliczenieError(BladProgramuError):
    """Kroki zamknięcia miesiąca i roku: kontrola, gotowość, wysyłka.
    Osobno od KPiR i ksiąg, bo kroki wołają wszystkie trzy tory."""


class FakturyError(BladProgramuError):
    """Wystawianie, korekty, księgowanie i odtworzenie faktur."""


#: Polecenie zastępcze odrzuconej faktury według serii (przed numerem `/`): zastępuje się ją tym samym
#: rodzajem dokumentu, bo numer odrzuconej nie wraca do puli.
POLECENIE_ZASTEPCZEJ: dict[str, str] = {
    "FV": "faktury wystaw ... --zastepuje {numer}",
    "ZAL": "faktury zaliczka ... --zastepuje {numer}",
    "ROZ": "faktury rozliczenie ... --zastepuje {numer}",
    "FK": "faktury koryguj ... (ponowna korekta tej samej faktury)",
}


class FakturaOdrzuconaError(FakturyError):
    """KSeF odmówił przyjęcia tej faktury.

    Wyjątek, a nie zwykły wynik, celowo: faktura odrzucona NIE ISTNIEJE w
    KSeF, więc nie wolno jej zaksięgować w KPiR ani wpuścić do rejestru
    VAT. Zwrócenie jej jako „wyniku wystawienia" znaczyłoby, że każdy
    wołający musi PAMIĘTAĆ o sprawdzeniu statusu przed księgowaniem —
    a pamiętanie zawodzi dokładnie tam, gdzie kosztuje najwięcej.

    Odmowa jest już ZAPISANA w bazie w chwili podniesienia wyjątku:
    faktura ma status `odrzucona` z powodem, próba wysyłki jest zamknięta.
    Wyjątek przerywa księgowanie, nie zapis odmowy."""

    kod = "faktury.odrzucona_przez_ksef"

    def __init__(self, komunikat: str, *, faktura_id: int, numer: str, powod: str | None) -> None:
        super().__init__(komunikat)
        self.faktura_id = faktura_id
        self.numer = numer
        self.powod = powod

    @classmethod
    def z_odmowy(cls, *, faktura_id: int, numer: str, powod: str | None) -> FakturaOdrzuconaError:
        """Wyjątek z treścią odmowy: ten sam tekst przy wystawieniu i w oknie,
        które o odmowie dowiaduje się z wpisu dziennika `faktura_odrzucona_ksef`
        (zapis bez odpowiedzi w trybie zdalnym)."""
        polecenie = POLECENIE_ZASTEPCZEJ[numer.split("/", 1)[0]].format(numer=numer)
        return cls(
            f"KSeF odrzucił fakturę {numer}: "
            f"{powod or 'bez podanego powodu'}. "
            "Faktura NIE istnieje w KSeF i nie została zaksięgowana. Popraw "
            "dane i wystaw fakturę zastępczą — numer odrzuconej nie wraca "
            f"do puli. Zastępczą wystawia się poleceniem `python -m eliczydlo {polecenie}`.",
            faktura_id=faktura_id,
            numer=numer,
            powod=powod,
        )


class KsefError(BladProgramuError):
    """KSeF: uwierzytelnienie, wysyłka, dosyłka, rozstrzyganie, pominięcia."""


class VatUeError(BladProgramuError):
    """Informacja VAT-UE i VAT-UEK (art. 100-101 ustawy o VAT): odmowa przed
    zapisem pliku albo przed odnotowaniem złożenia (kody `vat_ue.*`)."""


class OssError(BladProgramuError):
    """Procedura OSS (art. 130a-130d ustawy o VAT): rejestracja, próg sprzedaży na odległość,
    stawka państwa przy pozycji faktury i deklaracja VIU-DO (kody `oss.*`)."""


class VatJpkError(BladProgramuError):
    """Rejestr VAT, JPK_V7M, JPK_PKPiR, JPK_ST i bramka JPK (kody z
    prefiksami `rejestr_vat.` i `jpk.`)."""


class DeklaracjeError(BladProgramuError):
    """e-Deklaracje: bramka SOAP i UPO."""


class OdpytywanieUPOError(DeklaracjeError):
    """Bramka przyjęła dokument do przetwarzania (jest numer referencyjny),
    ale odpytywanie `requestUPO` padło (sieć, SOAP Fault, nie-XML). Numer
    jest w `ref_id` i w komunikacie, żeby stan dało się sprawdzić później."""

    kod = "edeklaracje.odpytywanie_upo"

    def __init__(self, ref_id: str, srodowisko: str, przyczyna: str) -> None:
        self.ref_id = ref_id
        self.srodowisko = srodowisko
        self.przyczyna = przyczyna
        super().__init__(
            f"Dokument wysłany, numer referencyjny: {ref_id}. Odpytywanie o UPO "
            f"przerwane: {przyczyna} Sprawdź stan później poleceniem "
            f"`edeklaracje status --plik <plik> --numer {ref_id} "
            f"--srodowisko {srodowisko}`."
        )


class PodatkiError(BladProgramuError):
    """PIT, CIT, profile, ubezpieczenie, składka roczna, art. 9a, ZUS DRA."""


class BankError(BladProgramuError):
    """Rachunki bankowe, wyciągi, import MT940 i CSV."""


class KolejkaError(BladProgramuError):
    """Odmowa kolejki: zły rodzaj, token albo przejście stanu."""


class DokumentyError(BladProgramuError):
    """Rejestr dokumentów i kopie załączników."""


class DuplikatDokumentuError(DokumentyError):
    """Ten dokument już jest w bazie — te same bajty albo ten sam numer
    KSeF. Nosi wskazanie istniejącego wiersza, żeby dało się pokazać
    człowiekowi, KIEDY i JAKO CO tamten wszedł, a nie tylko powiedzieć
    „już był"."""

    kod = "dokumenty.duplikat"

    def __init__(self, komunikat: str, istniejacy: Dokument) -> None:
        super().__init__(komunikat)
        self.istniejacy = istniejacy


class OknoError(BladProgramuError):
    """Okno programu: wątki, przełączanie podmiotu, okno zdalne i jego
    kopia. Powstaje po stronie okna i klienta łącza, nie przychodzi
    z serwera.

    Pole `wyslano` mówi, czy polecenie dotarło do serwera (odczyt zerwany
    po wysłaniu da się powtórzyć bezpiecznie); odmowa bez połączenia
    niesie kod `okno.brak_polaczenia`."""

    def __init__(self, tresc: str, *, kod: str = "", wyslano: bool = False) -> None:
        super().__init__(tresc, kod=kod)
        self.wyslano = wyslano

class WynikNierozstrzygniety(OknoError):
    """Zapis wysłany, odpowiedzi brak: serwer mógł go wykonać. `command_id` i
    `podmiot` wystarczą do zapytania `stan`."""

    kod = "okno.wynik_nierozstrzygniety"

    def __init__(self, tresc: str, *, command_id: str, podmiot: str, nazwa: str, kod: str = "") -> None:
        super().__init__(tresc, kod=kod)
        self.command_id = command_id
        self.podmiot = podmiot
        self.nazwa = nazwa




class KodekZdalnyError(BladProgramuError):
    """Wspólna klasa odmów kodeka (nadawca i odbiorca)."""


class KontoError(BladProgramuError):
    """Konta strony i logowanie oraz magazyn kontekstu (`konto.magazyn`)."""


class UstawieniaError(BladProgramuError):
    """Zmiana ustawień firmy odmowiona — data obowiązywania nie da się
    sparsować albo wypada w już zamkniętym miesiącu."""


class InicjacjaError(BladProgramuError):
    """Nie wolno założyć podmiotu w tym miejscu albo z tymi danymi.

    Odmowa zawsze przychodzi PRZED jakimkolwiek zapisem na dysk —
    procedura, która odmawia w połowie, zostawia katalog z configiem i bez
    bazy, czyli dokładnie ten stan pośredni, którego istnienie było
    powodem."""


class RejestrError(BladProgramuError):
    """Rejestr istnieje, ale nie da się go odczytać albo wpis jest
    sprzeczny (dwa podmioty o tym samym NIP-ie, dwa wpisy na ten sam
    config)."""


class PrzeniesienieError(BladProgramuError):
    """Odmowa przepisania ścieżek: brak wymaganego klucza albo zły argument."""


def nazwa_bledu(wyjatek: BaseException) -> str:
    """Następca nazwy klasy w napisach: kod przyczyny dla odmowy programu,
    nazwa klasy dla reszty (builtins, protokół okna zdalnego, sygnały)."""
    if isinstance(wyjatek, BladProgramuError):
        return wyjatek.kod or type(wyjatek).__name__
    return type(wyjatek).__name__
