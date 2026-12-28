"""Ekran „Centrum systemu > Diagnostyka".

`uslugi.diagnostyka.stan_systemu` agreguje dokładnie sześć obszarów, o
których program naprawdę coś wie (migracje, automat pobierania KSeF,
certyfikat/tokeny, reguły przepisowe, dysk, zaległe pliki). Ekran nie pokazuje
`PostgreSQL`, `Outbox/inbox`, `Dead-letter queue`, `correlation_id`,
numeracji incydentów ani bazy wiedzy naprawczej — to architektura
brokera komunikatów, której ten program nie ma i nie planuje.

## Sekrety — dlaczego ten ekran nie pokazuje więcej, niż dostaje

`uslugi.diagnostyka.StanSekretow` jest UBOGI Z ZAŁOŻENIA — żadne pole
z wartością sekretu. Ten ekran
renderuje WYŁĄCZNIE to, co ten typ niesie: obecność, środowisko, data
wygaśnięcia, liczba dni, i sam FAKT formatu zapisu hasła (zaszyfrowane
DPAPI / jawne — nigdy wartość). Dopisanie tu czegokolwiek więcej byłoby
błędem bezpieczeństwa, nie brakiem funkcji.

## Stan 3 (pusty pierwotny) — dlaczego akurat tu jest długotrwały

Pusta tabela niesie zdanie, a nie samą ramkę. Na tym ekranie stan 3 nie jest chwilą
między zleceniem a odpowiedzią: `okno_glowne.py::_odswiez_dane` CELOWO
tego ekranu nie odświeża (`stan_systemu` pyta Harmonogram Windows z
limitem 20 s), więc po wejściu na zakładkę i po każdym przełączeniu
podmiotu tabela wyników stoi pusta aż do kliknięcia „Uruchom pełny
test". Bez zdania (`_ZDANIE_WYNIKI_NIEURUCHOMIONE`) ten widok czyta się
jak „przetestowano, nic nie znaleziono" — czyli jak zielone `OK`, którego
nikt nie wystawił.

`Eksportuj zredagowany pakiet diagnostyczny` jest wyłączony NA STAŁE —
`uslugi.diagnostyka.eksportuj_pakiet` świadomie nie istnieje, dopóki nie
powstanie redaktor danych wrażliwych: eksport pakietu, który
miał być zredagowany, a nie jest, to najprostsza droga do wyniesienia
całej księgi w załączniku do zgłoszenia."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.diagnostyka import StanSystemu, certyfikat_waznosc_tekst

_POL_STAN = "centrum_diagnostyka_stan"
_POL_ZALEGLE = "centrum_diagnostyka_zalegle"

_NAGLOWKI_WYNIKI = ("Obszar", "Status", "Szczegóły", "Sprawdzono")

_POWOD_EKSPORT_WYLACZONY = (
    "Pakiet zawierałby dziennik zdarzeń z pełnymi danymi dokumentów. "
    "Redakcja nie jest zaimplementowana."
)

_ETYKIETA_STATUSU = {"ok": "⊘ Zdrowa", "uwaga": "● Uwaga", "brak": "○ Brak"}

# Stan 3
#: tabeli wyników. Ten ekran jest jedynym, który CELOWO stoi poza kaskadą
#: `OknoGlowne._odswiez_dane` (patrz tamtejszy komentarz: `stan_systemu`
#: pyta Harmonogram Windows z 20-sekundowym limitem), więc pusta tabela
#: przy wejściu na zakładkę jest tu stanem NORMALNYM i długotrwałym —
#: bez tego zdania wygląda identycznie jak „przetestowano, nic nie
#: znaleziono", czyli jak zielone `OK`, którego 
#: zabrania.
#: Zdanie stoi NAD obiema pustymi ramkami i mówi o obu — zmierzone na
#: zrzucie `ekran-21-diagnostyka.png` z tego biegu: przed uruchomieniem
#: testu goła jest nie tylko tabela wyników, ale i lista incydentów pod
#: nią („Brak zdarzeń w dzienniku." wpisuje dopiero `_pokaz_stan`).
_ZDANIE_WYNIKI_NIEURUCHOMIONE = (
    "Test diagnostyczny nie był jeszcze uruchomiony w tej sesji — kliknij "
    "„▷ Uruchom pełny test”. Pusta tabela wyników i pusta lista incydentów "
    "niżej nie znaczą „wszystko w porządku”."
)


class EkranCentrumDiagnostyka(QWidget):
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

        self._naglowek = naglowek_ekranu("Centrum systemu — Diagnostyka")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Tryb zdalny bez połączenia: diagnostyka sprawdza serwer.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie, użyj „Odśwież kopię” na pasku nad ekranem i uruchom test ponownie."
        )

        self._kafel_automat = QLabel("Automat pobierania KSeF: —")
        self._kafel_automat.setWordWrap(True)
        self._kafel_certyfikat = QLabel("Certyfikat KSeF: —")
        self._kafel_certyfikat.setWordWrap(True)
        self._kafel_haslo = QLabel("Format zapisu hasła .p12: —")
        self._kafel_audyt = QLabel("Zdarzenia (24h): —")

        self._etykieta_wyniki_puste = QLabel(_ZDANIE_WYNIKI_NIEURUCHOMIONE)
        self._etykieta_wyniki_puste.setWordWrap(True)

        self._tabela_wyniki = QTableWidget(0, len(_NAGLOWKI_WYNIKI))
        self._tabela_wyniki.setHorizontalHeaderLabels(_NAGLOWKI_WYNIKI)
        zastosuj_wyglad_tabeli(self._tabela_wyniki)
        # Nadpisuje `SingleSelection` z `zastosuj_wyglad_tabeli` — te
        # wyniki nie mają dalszej kaskady (żadnego panelu szczegółów
        # zależnego od zaznaczenia), więc nic tu nie ma czego zaznaczać.
        self._tabela_wyniki.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self._tabela_wyniki.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )

        # Stan 3
        # (test jeszcze nie uruchomiony) pokazuje `_pusty_wyniki` zamiast
        # gołej tabeli. `_etykieta_wyniki_puste` zostaje (test-pinned
        # tekst, patrz jej `.setText` niżej) i przenosi się nad
        # `karta_incydenty` — po zamianie tabeli wyników na `_pusty_
        # wyniki` to ONA jest jedynym widżetem, którego pustka wymaga
        # jeszcze wyjaśnienia.
        self._pusty_wyniki = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            naglowek="Test diagnostyczny nie był jeszcze uruchomiony",
            opis=(
                "Kliknij „▷ Uruchom pełny test”. Pusta tabela nie znaczy "
                "„wszystko w porządku”."
            ),
        )
        self._stos_wyniki = QStackedWidget()
        self._stos_wyniki.addWidget(self._tabela_wyniki)
        self._stos_wyniki.addWidget(self._pusty_wyniki)
        self._stos_wyniki.setCurrentWidget(self._pusty_wyniki)

        self._lista_incydentow = QListWidget()

        self._przycisk_test = QPushButton("▷ Uruchom pełny test")
        self._przycisk_test.setProperty("rola", "glowny")
        self._przycisk_zalegle = QPushButton("Zapisz zaległe pliki")
        self._przycisk_zalegle.setToolTip(
            "Zapisuje ponownie pliki, których zapis nie wyszedł na dysk (np. zamknięty w Excelu)."
        )
        self._wynik_zalegle = QLabel("")
        self._wynik_zalegle.setWordWrap(True)
        self._przycisk_eksport = QPushButton("⤓ Eksportuj zredagowany pakiet diagnostyczny")
        # Wyłączony NA STAŁE (stan 7) — patrz docstring modułu.
        self._przycisk_eksport.setEnabled(False)
        self._przycisk_eksport.setToolTip(_POWOD_EKSPORT_WYLACZONY)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_test)
        pasek.addWidget(self._przycisk_eksport)
        pasek.addWidget(self._przycisk_zalegle)
        pasek.addStretch()

        karta_srodowisko = Karta("Środowisko i sekrety")
        pojemnik_pasek = QWidget()
        pojemnik_pasek.setLayout(pasek)
        karta_srodowisko.dodaj(pojemnik_pasek)
        karta_srodowisko.dodaj(self._wynik_zalegle)
        for kafel in (
            self._kafel_automat,
            self._kafel_certyfikat,
            self._kafel_haslo,
            self._kafel_audyt,
        ):
            karta_srodowisko.dodaj(kafel)

        karta_wyniki = Karta("Wyniki testów diagnostycznych")
        karta_wyniki.dodaj(self._stos_wyniki)

        karta_incydenty = Karta("Incydenty (operacje nieudane)")
        karta_incydenty.dodaj(self._etykieta_wyniki_puste)
        karta_incydenty.dodaj(self._lista_incydentow)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(self._banner_polaczenia)
        uklad_tresci.addWidget(karta_srodowisko)
        uklad_tresci.addWidget(karta_wyniki)
        uklad_tresci.addWidget(karta_incydenty)

        # Obszar przewijania — patrz `screens/kontrahenci.py`, ten sam
        # powód: trzy karty razem mogą przerosnąć `1180 × 820`.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_test.clicked.connect(self.odswiez)
        self._przycisk_zalegle.clicked.connect(self.zapisz_zalegle)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_STAN, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZALEGLE, self._blad)

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_diagnostyke)

    def zapisz_zalegle(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_ZALEGLE, polecenia.ponow_zalegle_pliki)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — każdy
        podmiot ma własną bazę, więc dziennik zdarzeń, certyfikaty i
        stan migracji poprzedniego podmiotu nie mają tu czego robić.

        Tabela wyników wraca do stanu 3 ze ZDANIEM, nie do gołej pustki:
        ten ekran nie jest odświeżany kaskadą po przełączeniu podmiotu
        (patrz `okno_glowne.py::_odswiez_dane`), więc pusta tabela zostaje
        tu do czasu, aż właściciel sam kliknie „Uruchom pełny test" —
        bez zdania wyglądałaby jak wynik testu dla NOWEGO podmiotu."""
        self._tabela_wyniki.setRowCount(0)
        self._wynik_zalegle.setText("")
        self._etykieta_wyniki_puste.setText(_ZDANIE_WYNIKI_NIEURUCHOMIONE)
        self._stos_wyniki.setCurrentWidget(self._pusty_wyniki)
        self._lista_incydentow.clear()
        self._kafel_automat.setText("Automat pobierania KSeF: —")
        self._kafel_certyfikat.setText("Certyfikat KSeF: —")
        self._kafel_haslo.setText("Format zapisu hasła .p12: —")
        self._kafel_audyt.setText("Zdarzenia (24h): —")
        self._banner_polaczenia.hide()
        #: bez tego, zlecenie w locie w chwili przełączenia zostawia
        # `_przycisk_test` wyłączony NA ZAWSZE — jego zaległa odpowiedź
        # zostanie odrzucona przez `przyjmij` niżej, więc nic go już nie
        # odblokuje. Ekran jest wyjątkowo narażony: CELOWO wyłączony z
        # kaskady `OknoGlowne._odswiez_dane` (patrz docstring modułu),
        # więc żadne inne zdarzenie go nie ratuje.
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STAN:
            self._ustaw_zajety(False)
            self._banner_polaczenia.hide()
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZALEGLE:
            self._ustaw_zajety(False)
            if not isinstance(wynik, tuple) or len(wynik) != 2:
                self._wynik_zalegle.setText("Nie udało się odczytać wyniku zapisu zaległych plików.")
                return
            zapisane, bledy = wynik
            linie = [f"Zapisano: {sciezka}." for sciezka in zapisane] or ["Nie ma plików czekających na zapis."]
            linie += [f"Nie udało się zapisać: {blad}" for blad in bledy]
            self._wynik_zalegle.setText("\n".join(linie))

    def _pokaz_stan(self, stan: StanSystemu) -> None:
        # Zdanie stanu 3 znika DOPIERO tutaj, po odebraniu wyniku — nie w
        # `odswiez` przy zlecaniu. `stan_systemu` potrafi mielić kilka
        # sekund (Harmonogram Windows), a przez ten czas zdanie „test nie
        # był uruchomiony" jest nadal prawdziwe: tabela wciąż pokazuje to,
        # co pokazywała. Stanu 1 pilnuje `_ustaw_zajety` (wyłączony
        # przycisk), nie ta etykieta.
        self._etykieta_wyniki_puste.setText("")
        self._stos_wyniki.setCurrentWidget(
            self._tabela_wyniki if stan.pozycje else self._pusty_wyniki
        )
        self._tabela_wyniki.setRowCount(len(stan.pozycje))
        for wiersz, pozycja in enumerate(stan.pozycje):
            wartosci = (
                pozycja.obszar,
                _ETYKIETA_STATUSU.get(pozycja.status, pozycja.status),
                pozycja.szczegoly,
                pozycja.sprawdzono_tekst,
            )
            for kolumna, wartosc in enumerate(wartosci):
                self._tabela_wyniki.setItem(wiersz, kolumna, QTableWidgetItem(wartosc))

        if stan.automat_blad:
            # Stan 5, NIE „nigdy się nie pobrało": `harmonogram.
            # stan_automatu` sama rzuciła, a `automat` niesie WYŁĄCZNIE
            # wypełniacz ze samymi `None`/`False` (patrz `stan_systemu`) —
            # jego `.komunikat` brzmi jak gotowa, konkretna diagnoza
            # („Udane pobranie: NIGDY — zarejestruj zadanie…"), a jest
            # zmyślony: prawdziwy powód leży w `automat_blad`, nie w tym,
            # że nikt nigdy nie zarejestrował zadania.
            self._kafel_automat.setText(
                f"Automat pobierania KSeF: nie udało się sprawdzić "
                f"({stan.automat_blad}). Odśwież ponownie; jeśli się powtarza, "
                "sprawdź dziennik zdarzeń ręcznie."
            )
        else:
            self._kafel_automat.setText(f"Automat pobierania KSeF: {stan.automat.komunikat}")

        sekrety = stan.sekrety
        if stan.sekrety_blad:
            # Stan 5, NIE „nie znaleziono": `stan_sekretow` sama rzuciła
            # (np. `.p12` uszkodzony — `core.sekrety.SekretyError`), a
            # `sekrety` niesie WYŁĄCZNIE `_sekrety_puste` — czytanie
            # samego `certyfikat_obecny=False` pokazałoby tu „nie
            # znaleziono", udając brak certyfikatu tam, gdzie plik
            # istnieje, ale nie da się go odczytać. Trzy kafle, jedno
            # źródło błędu — nie trzy osobne domysły.
            komunikat = (
                f"nie udało się sprawdzić ({stan.sekrety_blad}). Sprawdź plik "
                ".p12/secrets.toml w katalogu sekretów ręcznie, potem odśwież "
                "ponownie."
            )
            self._kafel_certyfikat.setText(f"Certyfikat KSeF: {komunikat}")
            self._kafel_haslo.setText(f"Format zapisu hasła .p12: {komunikat}")
        else:
            if sekrety.certyfikat_obecny:
                self._kafel_certyfikat.setText(
                    f"Certyfikat KSeF ({sekrety.certyfikat_srodowisko}): "
                    f"{certyfikat_waznosc_tekst(sekrety)}."
                )
            elif sekrety.niesprawdzono_w_procesie:
                self._kafel_certyfikat.setText(
                    f"Certyfikat KSeF ({sekrety.certyfikat_srodowisko}): nie sprawdzono w tym procesie, "
                    "bo źródłem sekretów są poświadczenia systemd, a certyfikatu nie widać w tym procesie."
                )
            else:
                self._kafel_certyfikat.setText(
                    f"Certyfikat KSeF: nie znaleziono dla środowiska "
                    f"{sekrety.certyfikat_srodowisko}."
                )

            if sekrety.haslo_p12_zaszyfrowane is None:
                self._kafel_haslo.setText("Format zapisu hasła .p12: brak wpisu.")
            elif sekrety.haslo_p12_zaszyfrowane:
                self._kafel_haslo.setText(
                    f"Format zapisu hasła .p12: zaszyfrowane ({sekrety.haslo_p12_format})."
                )
            else:
                self._kafel_haslo.setText(
                    "Format zapisu hasła .p12: JAWNY TEKST — zaszyfruj poleceniem "
                    "„eliczydlo sekrety zaszyfruj-haslo-p12”."
                )


        if stan.zdarzenia_blad:
            # Stan 5, NIE „brak zdarzeń": `zdarzenia_od` sama rzuciła
            # — `zdarzenia_24h` niesie wtedy WYŁĄCZNIE `0`, tak
            # samo jak prawdziwe „nic się nie działo". Bez tego pola ten
            # kafel pokazywałby ciszę tam, gdzie program po prostu nie
            # umiał policzyć.
            self._kafel_audyt.setText(
                f"Zdarzenia (24h): nie udało się sprawdzić ({stan.zdarzenia_blad})."
            )
        elif stan.zdarzenia_24h:
            self._kafel_audyt.setText(f"Zdarzenia (24h): {stan.zdarzenia_24h}.")
        else:
            self._kafel_audyt.setText(
                "Zdarzenia (24h): brak zdarzeń w ostatnich 24 godzinach."
            )

        self._lista_incydentow.clear()
        if stan.nieudane_operacje_blad:
            # Analogicznie: `nieudane_operacje` niesie wtedy ``,
            # nieodróżnialne od prawdziwego „brak incydentów" bez tego
            # pola osobno.
            self._lista_incydentow.addItem(
                f"Nie udało się sprawdzić: {stan.nieudane_operacje_blad}"
            )
        elif stan.nieudane_operacje:
            self._lista_incydentow.addItems(list(stan.nieudane_operacje))
        else:
            self._lista_incydentow.addItem("Brak zdarzeń w dzienniku.")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_test.setEnabled(not zajety)
        self._przycisk_zalegle.setEnabled(not zajety)
        # `_przycisk_eksport` NIE jest tu dotykany — zostaje wyłączony na
        # stałe niezależnie od stanu „zajęty" (patrz docstring modułu).
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)
