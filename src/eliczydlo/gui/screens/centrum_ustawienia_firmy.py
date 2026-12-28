"""Ekran „Centrum systemu > Ustawienia firmy".

## Jak „Zapisz zmiany" zapisuje config.toml

Zapis idzie przez `uslugi.ustawienia.zapisz_dane_firmy`, tę samą usługę co strona i CLI.
Usługa zapisuje pola z białej listy do `config.toml` i wpis w dzienniku zdarzeń w jednej
transakcji. Ekran podaje skrót pliku z chwili odczytu: gdy plik zmienił się w międzyczasie,
zapis odmawia i nic nie nadpisuje.

Po zapisie ekran prosi okno o przeładowanie configu (`przeladowanie_zadane`) z komunikatem
„Zapisano: …” nazywającym zmienione pola. Gdy wynik zapisu jest nieznany (`WynikNierozstrzygniety`,
zapis wysłany, odpowiedzi brak), ekran nie pisze „Zapisano”, tylko mówi, że wynik jest nieznany,
i prosi o świeżą kopię danych.

Ekran pokazuje siedem pól z `config.toml`, które trafiają do faktur i deklaracji: nazwę, REGON,
adres, status VAT, kod urzędu skarbowego, e-mail i PKD, oraz NIP tylko do odczytu. Formy prawnej
nie zmienia się tutaj.

## Zdanie o zakresie zależy od formy prawnej

Zdanie pod nagłówkiem mówi, które pola są pokazane i dlaczego innych nie ma. Jednoosobowa działalność
nie ma KRS ani kapitału zakładowego. Spółka je ma, ale trzyma w sekcji `[spolka]` w `config.toml`,
której ten ekran nie zapisuje — to brak programu, nie właściwość podmiotu, i tak jest nazwany."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import WynikNierozstrzygniety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.ustawienia import DaneFirmy, WynikZapisu, ZmianaUstawienia, klucz_emaila

_POL_DANE = "centrum_ustawienia_firmy_dane"
_POL_ZAPISZ = "centrum_ustawienia_firmy_zapisz"
_POL_ZMIANA = "centrum_ustawienia_firmy_zmiana_danych"

#: Ekran, do którego okno wraca po zapisie (`OknoGlowne.zadano_przeladowanie_configu`).
CEL_PRZELADOWANIA = "centrum_ustawienia_firmy"

#: (etykieta, klucz `config.toml` w notacji "sekcja.pole", pole `DaneFirmy`)
#: — najpierw dane rejestrowe i adres, potem pola podatkowe. NIP tu nie ma: jest tylko do odczytu.
_POLA: tuple[tuple[str, str, str], ...] = (
    ("Nazwa firmy", "firma.nazwa", "nazwa"),
    ("REGON", "firma.regon", "regon"),
    ("Adres siedziby", "firma.adres", "adres"),
    ("Status podatnika VAT", "dzialalnosc.status_vat", "status_vat"),
    ("Kod urzędu skarbowego", "jpk.kod_urzedu_skarbowego", "kod_urzedu_skarbowego"),
    ("E-mail kontaktowy", "podatnik.email", "email"),
    ("PKD", "firma.pkd", "pkd"),
)

#: Klucz pola, które NIE jest polem wolnotekstowym: kod urzędu skarbowego
#: wybiera się z wykazu (`podatki.urzedy`, plik MF z `[sciezki] xsd`),
#: bo wpisany z ręki kod spoza wykazu odmawia dopiero przy pierwszym JPK
#: albo przelewie (`uslugi.ustawienia._sprawdz_kody_urzedow` sprawdza
#: dopiero zapis).
_KLUCZ_KODU_URZEDU = "jpk.kod_urzedu_skarbowego"

_BRAK_W_CONFIG = "Nie ustawiono w config.toml"

#: Zdanie o zakresie pól — po jednym na formę prawną.
#: Słownik, a nie `if`, i po `forma_prawna`, a nie po
#: `rodzaj_ksiegi`: mowa o KRS i CIT, czyli o cechach formy prawnej
#: podmiotu, nie o tym, jaką księgę prowadzi. Brakująca forma prawna ma
#: wywalić `KeyError` przy budowie ekranu, a nie dobrać zdanie na chybił
#: trafił — to ta sama zasada, co odmowa `Konfiguracja.forma_prawna`.
_ZAKRES_POL: dict[str, str] = {
    "jdg": (
        "Pokazane są pola z config.toml, które trafiają do faktur i deklaracji: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "NIP jest tylko do odczytu. Jednoosobowa działalność nie ma KRS ani kapitału zakładowego, "
        "a formy prawnej nie zmienia się na tym ekranie."
    ),
    "sp_zoo": (
        "Pokazane są pola z config.toml, które ten ekran umie zapisać: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "NIP jest tylko do odczytu. KRS, kapitał zakładowy i organ zatwierdzający spółki są w sekcji "
        "[spolka] w config.toml i zmienia się je tam ręcznie."
    ),
    "sp_cywilna": (
        "Pokazane są pola z config.toml, które ten ekran umie zapisać: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "NIP jest tylko do odczytu. Spółka cywilna nie ma KRS ani kapitału zakładowego; "
        "wspólników i ich udziały prowadzi ekran wspólników spółki."
    ),
}

_OSTRZEZENIE_ZAPISU = "Zmiana wpływa na treść PRZYSZŁYCH faktur i deklaracji."
_WYNIK_NIEZNANY = (
    "Wynik zapisu jest nieznany: serwer mógł zapisać zmianę, a odpowiedzi brak. "
    "Okno pobiera świeżą kopię danych firmy; sprawdź je, zanim zapiszesz ponownie."
)


class EkranCentrumUstawieniaFirmy(QWidget):
    #: (cel, komunikat) — okno przeładowuje config i pokazuje ekran `cel` z komunikatem.
    przeladowanie_zadane = Signal(str, str)

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )

        self._naglowek = naglowek_ekranu("Centrum systemu — Ustawienia firmy")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Tryb zdalny bez połączenia: dane firmy są w configu serwera.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad ekranem; ten ekran wczyta się wtedy sam."
        )

        self._info_zakres = QLabel(_ZAKRES_POL[cfg.forma_prawna])
        self._info_zakres.setWordWrap(True)

        self._dane_biezace: DaneFirmy | None = None
        self._pola: dict[str, QLineEdit] = {}
        #: NIP tylko do odczytu: poza `self._pola`, więc nie wchodzi do zapisu.
        self._pole_nip = QLineEdit()
        self._pole_nip.setReadOnly(True)
        #: Kod urzędu poza `self._pola`: to QComboBox, nie QLineEdit, a
        #: `clear()` na comboboxie USUWAŁBY wpisy wykazu zamiast czyścić
        #: wybór (patrz `_podmiot_zmieniony`).
        self._combo_kodu_urzedu = self._zbuduj_combo_kodu_urzedu(cfg)
        #: Indeks tymczasowego wpisu „kod spoza wykazu" w comboboxie
        #: (kod podstawiony ręcznie do config.toml), `-1` gdy go nie ma.
        self._indeks_kodu_spoza_wykazu = -1
        #: Klucz e-maila zależy od formy prawnej (`klucz_emaila`), reszta pól jest stała z `_POLA`.
        self._pozycje = tuple(
            (etykieta, klucz_emaila(cfg) if atrybut == "email" else klucz, atrybut)
            for etykieta, klucz, atrybut in _POLA
        )
        formularz = QFormLayout()
        formularz.addRow("NIP:", self._pole_nip)
        for etykieta, klucz, _atrybut in self._pozycje:
            if klucz == _KLUCZ_KODU_URZEDU:
                formularz.addRow(f"{etykieta}:", self._combo_kodu_urzedu)
                continue
            pole = QLineEdit()
            self._pola[klucz] = pole
            formularz.addRow(f"{etykieta}:", pole)

        self._pole_obowiazuje_od = QLineEdit()
        self._pole_obowiazuje_od.setPlaceholderText("RRRR-MM-DD")
        formularz.addRow("Obowiązuje od:", self._pole_obowiazuje_od)

        self._ostrzezenie_zapisu = QLabel(_OSTRZEZENIE_ZAPISU)
        self._ostrzezenie_zapisu.setWordWrap(True)

        self._przycisk_zapisz = QPushButton("Zapisz zmiany")
        self._przycisk_zapisz.setProperty("rola", "glowny")
        self._przycisk_anuluj = QPushButton("Anuluj")
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_zapisz)
        pasek.addWidget(self._przycisk_anuluj)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        karta = Karta("Dane rejestrowe firmy")
        karta.dodaj(self._info_zakres)
        pojemnik_formularz = QWidget()
        pojemnik_formularz.setLayout(formularz)
        karta.dodaj(pojemnik_formularz)
        karta.dodaj(self._ostrzezenie_zapisu)
        pojemnik_pasek = QWidget()
        pojemnik_pasek.setLayout(pasek)
        karta.dodaj(pojemnik_pasek)

        # Zmiana danych w CEIDG i NIP-8 dotyczy JDG; spółka zgłasza zmiany do KRS.
        self._zmiana_jdg = not prowadzi_ksiegi_handlowe(cfg)
        self._pole_dzien_zmiany = QLineEdit()
        self._pole_dzien_zmiany.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_zmiana = QPushButton("Zapisz dzień zmiany")
        dni = rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, date.today())
        # Spółka cywilna nie ma wpisu w CEIDG, tylko zgłoszenie NIP-2 w tym samym terminie. Formy czytamy z
        # surowego configu, jak `prowadzi_ksiegi_handlowe`, bo `cfg.forma_prawna` odmawia na starych configach.
        if cfg.dane_surowe.get("firma", {}).get("forma_prawna") == "sp_cywilna":
            tytul_karty = "Zmiana danych w NIP-2"
            dokument = (
                f"Zmianę danych trzeba zgłosić NIP-2 w ciągu {dni} dni od zmiany "
                "(art. 9 ust. 1 ustawy o zasadach ewidencji i identyfikacji podatników i płatników). "
            )
        else:
            tytul_karty = "Zmiana danych w CEIDG i NIP-8"
            dokument = (
                f"Zmianę danych zgłasza się wnioskiem o zmianę wpisu w CEIDG w ciągu {dni} dni od zmiany; "
                "ten wniosek aktualizuje też dane zgłoszenia NIP. "
            )
        self._napis_zmiany = napis_zawijany(dokument + "Wpisz dzień zmiany: program pokaże termin w skrzynce pracy.")
        karta_zmiany = Karta(tytul_karty)
        karta_zmiany.dodaj(self._napis_zmiany)
        karta_zmiany.dodaj(self._pole_dzien_zmiany)
        karta_zmiany.dodaj(self._przycisk_zmiana)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(self._banner_polaczenia)
        uklad_tresci.addWidget(karta)
        if self._zmiana_jdg:
            uklad_tresci.addWidget(karta_zmiany)
        uklad_tresci.addStretch()

        # Wysokość (pomiar z nałożonym `styl.arkusz`): osiem
        # pól formularza + pasek akcji, z QSS, dają `minimumSizeHint`
        # wysokości > 681 px (budżet stosu ekranów przy oknie 820 px) —
        # ten sam powód i to samo lekarstwo co `screens/kontrahenci.py`:
        # obszar przewijania zamiast żądania pełnej wysokości treści od
        # okna nadrzędnego.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_zapisz.clicked.connect(self._zapisz)
        self._przycisk_zmiana.clicked.connect(self._zapisz_zmiane_danych)
        self._przycisk_anuluj.clicked.connect(self._anuluj)
        self._przycisk_odswiez.clicked.connect(self.odswiez)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_DANE, self._blad)
        router.zarejestruj(_POL_ZAPISZ, self._blad)
        router.zarejestruj(_POL_ZMIANA, self._blad)

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_DANE, polecenia.pobierz_dane_firmy)

    def _zbuduj_combo_kodu_urzedu(self, cfg: Konfiguracja) -> QComboBox:
        """Lista wyboru kodu z wykazu urzędów skarbowych: PIERWSZA opcja
        pusta („nie ustawiono w config.toml"), dalej wpisy wykazu w kolejności
        kodów. Czyszczenie pola musi być JAWNĄ opcją, nie usuwaniem wpisu z
        configu — pusty `config.toml` to ustawienie niepełne, które program
        i tak odmówi przy pierwszym JPK (`Konfiguracja.kod_urzedu_skarbowego`)."""
        combo = QComboBox()
        combo.addItem(_BRAK_W_CONFIG, userData="")
        for wpis in podatki_urzedy.wykaz_dla(cfg):
            combo.addItem(f"{wpis.kod} — {wpis.nazwa}", userData=wpis.kod)
        combo.setCurrentIndex(0)
        return combo

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """`config.toml` jest ZWIĄZANY z procesem (jeden proces = jeden
        podmiot), więc dane firmy formalnie się tu nie zmieniają — pola są
        mimo to czyszczone NATYCHMIAST, żeby nie zostawić na ekranie edycji
        rozpoczętej dla poprzedniego podmiotu.

        `_ustaw_zajety(False)`: bez tego zlecenie w locie w chwili
        przełączenia zostawiało `_przycisk_zapisz`/`_przycisk_anuluj`/
        `_przycisk_odswiez` wyłączone NA ZAWSZE — zaległa odpowiedź ginie
        w `przyjmij` w `_wynik_gotowy`/`_blad`, nic już ich nie
        odblokuje."""
        self._dane_biezace = None
        self._pole_nip.clear()
        for pole in self._pola.values():
            pole.clear()
        self._pokaz_kod_urzedu("")
        self._banner_polaczenia.hide()
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._banner_polaczenia.hide()
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPISZ:
            self._ustaw_zajety(False)
            self._przeladuj_po_zapisie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZMIANA:
            self._ustaw_zajety(False)
            self._pole_dzien_zmiany.clear()
            # Zdanie o skutku (termin albo informacja, że minął) składa usługa, nie okno.
            QMessageBox.information(self, "Zapisano", str(wynik))

    def _przeladuj_po_zapisie(self, wynik: WynikZapisu) -> None:
        """Zapis się udał: okno przeładowuje config, a ekran pokazuje, co zapisano (nazwami pól z formularza)."""
        nazwy = {klucz: etykieta.lower() for etykieta, klucz, _atrybut in self._pozycje}
        zapisane = ", ".join(nazwy.get(z.klucz, z.klucz) for z in wynik.zastosowane)
        self.przeladowanie_zadane.emit(CEL_PRZELADOWANIA, f"Zapisano: {zapisane}.")

    def _pokaz_dane(self, dane: DaneFirmy) -> None:
        self._dane_biezace = dane
        self._pole_nip.setText(dane.nip)
        for etykieta, klucz, atrybut in self._pozycje:
            wartosc = getattr(dane, atrybut)
            if klucz == _KLUCZ_KODU_URZEDU:
                self._pokaz_kod_urzedu(wartosc)
                continue
            self._pola[klucz].setText(wartosc)
            self._pola[klucz].setPlaceholderText(_BRAK_W_CONFIG)
        self._pole_obowiazuje_od.setText(date.today().isoformat())

    def _pokaz_kod_urzedu(self, kod: str) -> None:
        """Pokazuje kod z configu na liście wyboru. Kod podstawiony ręcznie
        do config.toml może być SPOZA wykazu: wtedy dostaje tymczasowy wpis
        z adnotacją, bo ekran ma pokazywać stan configu uczciwie, a nie
        udawać wyboru z listy, którego nie ma. Zapis takiego kodu i tak
        odmawia (`uslugi.ustawienia._sprawdz_kody_urzedow`), a pole bez
        zmiany nie trafia w ogóle do zapisu."""
        combo = self._combo_kodu_urzedu
        if self._indeks_kodu_spoza_wykazu >= 0:
            combo.removeItem(self._indeks_kodu_spoza_wykazu)
            self._indeks_kodu_spoza_wykazu = -1
        indeks = combo.findData(kod)
        if indeks >= 0:
            combo.setCurrentIndex(indeks)
            return
        combo.addItem(f"{kod} — kod spoza wykazu", userData=kod)
        self._indeks_kodu_spoza_wykazu = combo.count() - 1
        combo.setCurrentIndex(self._indeks_kodu_spoza_wykazu)

    def _kod_urzedu_nowa(self) -> str:
        kod = self._combo_kodu_urzedu.currentData()
        return str(kod) if kod else ""

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_zapisz.setEnabled(not zajety)
        self._przycisk_anuluj.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy`
        # wyżej ma tę zapadkę, `_blad` jej nie miała — błąd zaległego
        # zlecenia (z podmiotu, który właściciel już opuścił) pokazywałby
        # okno komunikatu opisujące podmiot, który nie jest już na
        # ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_DANE and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        if id_polecenia == _POL_ZAPISZ and isinstance(wyjatek, WynikNierozstrzygniety):
            # Zapis mógł dojść do serwera: nie piszemy „Zapisano”, okno wczyta kopię od nowa.
            self.przeladowanie_zadane.emit(CEL_PRZELADOWANIA, _WYNIK_NIEZNANY)
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _zapisz_zmiane_danych(self) -> None:
        try:
            dzien = date.fromisoformat(self._pole_dzien_zmiany.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Zły dzień", "Podaj dzień zmiany danych w postaci RRRR-MM-DD.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZMIANA,
            polecenia.zapisz_zmiane_danych_podmiotu,
            dzien,
            opis=f"Zmiana danych w CEIDG i NIP-8 z dnia {dzien.isoformat()}.",
        )

    def _anuluj(self) -> None:
        if self._dane_biezace is not None:
            self._pokaz_dane(self._dane_biezace)

    def _zmiany(self) -> tuple[ZmianaUstawienia, ...]:
        dane = self._dane_biezace
        if dane is None:
            return ()
        obowiazuje_od = self._pole_obowiazuje_od.text().strip()
        zmiany = []
        for _etykieta, klucz, atrybut in self._pozycje:
            wartosc_obecna = getattr(dane, atrybut)
            if klucz == _KLUCZ_KODU_URZEDU:
                wartosc_nowa = self._kod_urzedu_nowa()
            else:
                wartosc_nowa = self._pola[klucz].text().strip()
            if wartosc_nowa != wartosc_obecna:
                zmiany.append(
                    ZmianaUstawienia(
                        klucz=klucz,
                        z_wartosci=wartosc_obecna,
                        na_wartosc=wartosc_nowa,
                        obowiazuje_od=obowiazuje_od,
                    )
                )
        return tuple(zmiany)

    def _zapisz(self) -> None:
        zmiany = self._zmiany()
        if not zmiany:
            QMessageBox.information(self, "Brak zmian", "Nie wprowadzono żadnych zmian.")
            return
        obowiazuje_od = self._pole_obowiazuje_od.text().strip()
        if not obowiazuje_od:
            QMessageBox.warning(
                self, "Brak daty", "Podaj datę obowiązywania zmian (RRRR-MM-DD)."
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ,
            polecenia.zapisz_ustawienia_firmy,
            zmiany,
            obowiazuje_od_tekst=obowiazuje_od,
            oczekiwany_skrot=self._dane_biezace.skrot_configu if self._dane_biezace else "",
            opis=(
                "Zmiana danych rejestrowych firmy: "
                + ", ".join(z.klucz for z in zmiany)
                + f" (obowiązuje od {obowiazuje_od})."
            ),
        )
