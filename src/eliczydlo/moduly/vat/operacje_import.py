"""Operacja sprawdzenia importu towarów w deklaracji. Żadnych reguł ani zapisu, tylko opis pól i wynik."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_import
from eliczydlo.moduly.vat.dane_import import DaneImportu33a
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaImportu = Operacja[DaneImportu33a, Obliczenie, Never, Never]


def _zdanie(w: Obliczenie) -> str:
    if not usluga_import.czy_w_deklaracji(w):
        return "Import nie zostanie rozliczony w deklaracji. Zapłać VAT w urzędzie celnym albo uzupełnij dokumenty."
    termin = w.termin("vat.import_korekta")
    if termin is None:
        raise ValueError("Obliczenie importu nie ma terminu korekty.")
    return f"Import rozliczysz w deklaracji. Korektę złożysz najpóźniej {termin.dzien:%d.%m.%Y}."


OPERACJE: tuple[OperacjaImportu, ...] = (
    Operacja(
        klucz="vat.import_sprawdz",
        nazwa="Sprawdź import towarów w deklaracji",
        opis="Czy import towarów rozliczysz w deklaracji i do kiedy ją skorygować. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DaneImportu33a,
        wykonaj=usluga_import.sprawdz_import,
        pola=(
            PoleWejscia(nazwa="dlug_celny", etykieta="Dzień powstania długu celnego"),
            PoleWejscia(
                nazwa="zaswiadczenia",
                etykieta="Najstarsze zaświadczenie o braku zaległości",
                nieobowiazkowe=True,
                podpowiedz="Puste znaczy, że nie złożono zaświadczenia",
            ),
            PoleWejscia(nazwa="oswiadczenie", etykieta="Złożono oświadczenie o braku zaległości"),
            PoleWejscia(nazwa="dokumenty_u_naczelnika", etykieta="Naczelnik ma aktualne dokumenty firmy"),
            PoleWejscia(nazwa="przedstawiciel", etykieta="Zgłoszenie robi przedstawiciel bezpośredni albo pośredni"),
            PoleWejscia(
                nazwa="aeo_lub_uproszczenie",
                etykieta="Firma ma status AEO albo pozwolenie na uproszczenie",
            ),
            PoleWejscia(
                nazwa="przedstawiciel_uzupelnienie_lub_zamkniecie",
                etykieta="Przedstawiciel złożył zgłoszenie uzupełniające albo rozliczenie zamknięcia",
                podpowiedz="Liczy się od 1.01.2027 tak jak zgłoszenie celne",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
