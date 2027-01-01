"""Podstawy Ordynacji podatkowej, na które powołują się reguły wielu modułów."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Art. 63 § 1 zaokrągla podstawy i kwoty podatków do pełnych złotych od 50 groszy w górę.
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

# Art. 63 § 3 wyłącza zaokrąglenie do złotych przy zaliczaniu wpłaty, która nie pokrywa długu z odsetkami.
OP_63_3 = Podstawa("DU/1997/926", "art. 63 § 3")

# Art. 55 § 2: wpłata nie pokrywająca długu z odsetkami dzieli się proporcjonalnie na należność i odsetki.
OP_55_2 = Podstawa("DU/1997/926", "art. 55 § 2")

# Art. 61 § 1 i 1a-1b, § 3 pkt 1: forma zapłaty podatku zależy od księgi, opłaty skarbowej i mikroprzedsiębiorcy.
OP_61_1 = Podstawa("DU/1997/926", "art. 61 § 1")
OP_61_1A = Podstawa("DU/1997/926", "art. 61 § 1a")
OP_61_1B = Podstawa("DU/1997/926", "art. 61 § 1b")
OP_61_3_1 = Podstawa("DU/1997/926", "art. 61 § 3 pkt 1")

# Art. 62 § 1a: wpłatę zalicza się najpierw na koszty doręczonego upomnienia. § 6 wyłącza wpłaty na import z innych długów.
OP_62_1A = Podstawa("DU/1997/926", "art. 62 § 1a")
OP_62_6 = Podstawa("DU/1997/926", "art. 62 § 6")

# Art. 53 § 1 i 2 określa, od czego liczą się odsetki, a § 4 wyjaśnia, kiedy ich nie ma.
OP_53_1 = Podstawa("DU/1997/926", "art. 53 § 1")
OP_53_2 = Podstawa("DU/1997/926", "art. 53 § 2")
OP_53_4 = Podstawa("DU/1997/926", "art. 53 § 4")

# Art. 54 § 1 pkt 5 ustala, że odsetek poniżej trzykrotności opłaty za polecenie się nie nalicza.
OP_54_1_5 = Podstawa("DU/1997/926", "art. 54 § 1 pkt 5")

# Art. 56 i 56c: stawka odsetek zmienia się w dniu zmiany stopy lombardowej NBP.
OP_56_1 = Podstawa("DU/1997/926", "art. 56 § 1")
OP_56C = Podstawa("DU/1997/926", "art. 56c")

# Art. 56a i 56b: stawka obniżona i podwyższona to mnożnik stawki podstawowej.
OP_56A_1 = Podstawa("DU/1997/926", "art. 56a § 1")
OP_56B = Podstawa("DU/1997/926", "art. 56b")

# Rozporządzenie o naliczaniu odsetek: wzór Kz × L × O / 365 i jego odmiany dla stawek obniżonej i podwyższonej.
ODS_2_1 = Podstawa("DU/2005/1373", "§ 2 ust. 1")
ODS_2A_1 = Podstawa("DU/2005/1373", "§ 2a ust. 1")
ODS_2B_1 = Podstawa("DU/2005/1373", "§ 2b ust. 1")

# Art. 13a ust. 1 ustawy o przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych.
OPOZ_13A_1 = Podstawa(
    "DU/2013/403",
    "art. 13a ust. 1",
    "w terminie do dnia 30 kwietnia roku bezpośrednio następującego po roku, "
    "w którym ich indywidualne dane zostały podane do publicznej wiadomości",
)
