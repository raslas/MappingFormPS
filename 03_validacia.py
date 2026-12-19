# -*- coding: utf-8 -*-
"""
Validácia údajov v GeoPackage MapovaniePrePS pre zadané územie SKUEV.

Kontroluje tabuľky tblHabHlavna, tblHabDruhy, tblHabBiotopy,
tblHabBiotopyOpatrenia a tblAktivity podľa pravidiel vo validacia.txt.
Polygóny s vyplneným [polygon_id_form] sa nekontrolujú – ich údaje sú
vedené na polygóne, ktorého [RECORDID] je v tomto poli uvedené, a ten sa
kontroluje samostatne. Počet preskočených polygónov je uvedený v reporte.
Výnimka: ak má taký polygón vlastné druhy a ich zoznam sa líši od druhov
zdrojového polygónu, doplní sa im [kod_kbx] rovnako ako ostatným polygónom
(podľa biotopov zdroja, ktoré export polygónu priradí; ak zdroj biotopy nemá,
podľa vlastných). Exporty totiž vlastné druhy polygónu spájajú s druhmi
zdroja (vlastné majú prednosť).
Pri polygóne celom pokrytom biotopom VOD15b (100 %, bez diagnostických
druhov) sa nekontrolujú druhy v tblHabDruhy ani pokryvnosť etáží [e0]–[e3].

Opravy zapisované do GPKG (pred zápisom sa vytvorí záloha):
  - [KOD_UEV]                 -> nastaví sa na kód územia z parametra
                                 (polygóny dokreslené v teréne ho nemajú)
  - prázdny [datum]           -> doplní sa z priestorovo najbližšieho polygónu s dátumom
  - [hlavny_mapovatel]        -> nastaví sa podľa skuev_mapovatel.txt,
                                 ale len ak sa od neho líši
  - [typ_polygon]             -> nastaví sa podľa biotopov polygónu: 'A', ak má
                                 nelesný biotop (kód nezačína na LES) národného
                                 alebo európskeho významu, inak 'B' (aj bez
                                 biotopov). Významný je kód 2023, ktorý má
                                 v Katalógu 2023 (botany_app.sqlite) príznak
                                 „národný“ alebo kód Natura 2000 A ZÁROVEŇ
                                 niektorý jeho kód 2002 (prevodník) je v prílohe
                                 č. 1 vyhlášky 170/2021 Z. z. (biotopy_vyhlaska_
                                 170_2021.txt) – napr. VOD15b má príznak len
                                 v katalógu, preto významný nie je; naopak VOD03
                                 (= Vo 7 v časti B vyhlášky) je významný, hoci ho
                                 katalóg (2023) neoznačuje. Nadradené
                                 kódy bez príznaku (VOD01, LKP10...) a skupiny
                                 (XX, LKP, Z...) významné nie sú. Polygón
                                 s vyplneným [polygon_id_form] dostane typ
                                 zdrojového polygónu.
  - duplicitné záznamy v tblHabDruhy (zhodné [fkRECORDID], [KOD] a [etaz])
                              -> zlúčia sa do jedného záznamu bez straty
                                 vyplnených hodnôt: najvyššia [POKRYVNOST]
                                 a [pokryvnost_perc], prázdne stĺpce sa doplnia
                                 zo zlúčených záznamov; záznamy s rozdielnym
                                 [kod_kbx] ostanú samostatné (varovanie)
  - duplicitné záznamy v tblHabBiotopy (zhodné [fkRECORDID], [biotop_cislo_new]
    a [biotop_pokryv])        -> ponechá sa záznam s najviac informáciami
                                 (opatrenia, vyplnené stĺpce), jeho prázdne
                                 hodnoty sa doplnia zo zmazaných duplicít
  - duplicitné záznamy v tblAktivity (zhodné [fkRECORDID] a [Aktivita])
    a v tblHabBiotopyOpatrenia (zhodné [fkHabBiotopyID] a [kod_opatrenia])
                              -> zmažú sa, ponechá sa záznam s najviac
                                 vyplnenými stĺpcami a jeho prázdne hodnoty sa
                                 doplnia zo zmazaných; ak majú duplicity
                                 rozdielne vyplnené hodnoty, nezlučujú sa
                                 (varovanie)
  - [biotop_cislo_new]       -> kontroluje sa, že každý polygón má aspoň
                                 jeden záznam v tblHabBiotopy s vyplnenou hodnotou
  - prázdny [biotop_cislo]     -> doplní sa [kod_2002] z prevodníka
                                 tblHabMapping_kod2002_kod2023.txt podľa
                                 [biotop_cislo_new]=[kod_2023]; ak má kód viac
                                 možností, zapíše sa iba varovanie
  - prázdny [kod_kbx] v komplexe biotopov (žiadny druh polygónu nemá [kod_kbx]
    z [biotop_cislo_new])     -> druhom polygónu, ktoré sú podľa Katalógu
                                 biotopov 2023 diagnostické pre menšinový
                                 biotop, sa doplní jeho kód; ak sa žiaden
                                 nenájde, zapíše sa chyba (pri polygóne
                                 s [polygon_id_form] iba varovanie)

Ostatné pravidlá sa iba reportujú ako chyby (konzola + textový súbor
SKUEV####_ValidationReport_YYYYMMDD_HHMM.txt v priečinku SKUEV####).

Nahratie do QFieldCloud: ak validácia zapísala do GPKG zmeny, skript sa na
konci opýta, či ich má nahrať do projektu SKUEV#### v QFieldCloud (len pri
spustení v konzole). Pred nahratím overí verziu GPKG na cloude:
  - zhodná s GPKG pred validáciou (zálohou) alebo so staršou lokálnou zálohou
    -> na cloude nie je nič nové, súbor sa nahrá;
  - zhodná s aktuálnym GPKG -> už je nahratý, nič sa nerobí;
  - iná -> na cloude je verzia, ktorá lokálne nie je (napr. synchronizácia
    z terénu); NENAHRÁ sa – treba ju stiahnuť (02_sync_changed_gpkg.py)
    a validáciu spustiť znova.
Po nahratí sa porovná MD5 súboru na cloude s lokálnym. Prihlasovacie údaje
sú v .env (QFIELDCLOUD_USERNAME, QFIELDCLOUD_PASSWORD), treba balíky
qfieldcloud-sdk a python-dotenv.
"""

import collections
import glob
import hashlib
import math
import os
import re
import shutil
import sqlite3
import struct
import sys
from datetime import datetime
from pathlib import Path

# slovenské znaky aj v konzole s cp1252
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CLOUD_DIR = r"C:\Users\RASLAS\QField\cloud"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MAPOVATEL_FILE = os.path.join(SCRIPT_DIR, "skuev_mapovatel.txt")
MAPPING_FILE = os.path.join(SCRIPT_DIR, "tblHabMapping_kod2002_kod2023.txt")
CATALOG_ACCDB = r"C:\sr\katalogy\OK_katalog_biotopov_79MB.accdb"
# [typ_polygon]: Katalóg 2023 s príznakmi významu (národný / Natura 2000)
# a príloha č. 1 vyhlášky 170/2021 Z. z. (kódy 2002) – musia platiť obe
BOTANY_DB = r"C:\wamp64\www\bot\data\botany_app.sqlite"
VYHLASKA_FILE = os.path.join(SCRIPT_DIR, "biotopy_vyhlaska_170_2021.txt")
# Významné aj bez príznaku v katalógu: VOD03 = Vo 7 Makrofytná vegetácia plytkých
# stojatých vôd (časť B vyhlášky v znení od 1. 1. 2025; katalóg vyšiel v 2023).
# VOD02 (čiastočne Vo 2) ostáva nevýznamný. Rozhodnutie zadávateľa 2026-12-19.
EXTRA_IMPORTANT = {"VOD03"}
GPKG_NAME = "MapovaniePrePS.gpkg"
QFC_API_URL = "https://app.qfield.cloud/api/v1/"
# biotopy bez diagnostických druhov – nepočítajú sa do komplexu pri kontrole [kod_kbx]
# (porovnáva sa s kódom prevedeným na veľké písmená, preto .upper())
KBX_EXEMPT_CODES = {c.upper() for c in (
    "BRP01", "KRO11", "KRO12", "RAS04", "SKA08", "SKA09",
    "LES11", "XX06", "VOD15a", "VOD15b", "LES", "LKP",
    "NI", "O", "T", "V", "Vr", "Z", "IS", "G", "E", "CH", "I",
)}
# biotopy Katalógu 2023, ktoré nie sú národného významu ani Natura 2000 –
# nekontroluje sa pri nich kvalita/manažment/vyhliadky ani opatrenia
NON_PROTECTED_CODES = {c.upper() for c in (
    "VOD02", "VOD03", "VOD08", "VOD10", "VOD11", "VOD14", "VOD15a", "VOD15",
    "BRP01", "BRP06", "BRP07", "BRP08b", "KRO04", "KRO05", "KRO11", "KRO12",
    "SKA09", "LES11", "XX01", "XX02", "XX03a", "XX03b", "XX03c",
    "XX04a", "XX04b", "XX04c", "XX04d", "XX04e", "XX04f",
    "XX05", "XX06", "XX07", "XX08", "LKP"
)}
# biotopy bez diagnostických druhov – ak pokrývajú celý polygón (100 %),
# nekontrolujú sa druhy v tblHabDruhy ani pokryvnosť etáží [e0]–[e3]
NO_SPECIES_CODES = {c.upper() for c in ("VOD15b",)}
# Braun-Blanquetova stupnica [POKRYVNOST] od najnižšej (formulár ponúka 1, 2a, 2b, 3)
POKRYVNOST_ORDER = ["r", "+", "1", "2m", "2a", "2b", "3", "4", "5"]


# ----------------------------------------------------------------------
# Geometria: GPKG blob -> stred (centroid bounding boxu)
# ----------------------------------------------------------------------

def _wkb_points(buf, offset, points):
    """Rekurzívne pozbiera súradnice z WKB geometrie, vráti nový offset."""
    byte_order = buf[offset]
    endian = "<" if byte_order == 1 else ">"
    (gtype,) = struct.unpack_from(endian + "I", buf, offset + 1)
    offset += 5

    has_z = bool(gtype & 0x80000000) or (gtype % 10000) // 1000 in (1, 3)
    has_m = bool(gtype & 0x40000000) or (gtype % 10000) // 1000 in (2, 3)
    dims = 2 + has_z + has_m
    base = gtype & 0x0FFFFFFF
    base %= 1000

    if base == 1:  # Point
        vals = struct.unpack_from(endian + "d" * dims, buf, offset)
        points.append((vals[0], vals[1]))
        return offset + 8 * dims
    if base == 2:  # LineString
        (n,) = struct.unpack_from(endian + "I", buf, offset)
        offset += 4
        for _ in range(n):
            vals = struct.unpack_from(endian + "d" * dims, buf, offset)
            points.append((vals[0], vals[1]))
            offset += 8 * dims
        return offset
    if base == 3:  # Polygon
        (nrings,) = struct.unpack_from(endian + "I", buf, offset)
        offset += 4
        for _ in range(nrings):
            (n,) = struct.unpack_from(endian + "I", buf, offset)
            offset += 4
            for _ in range(n):
                vals = struct.unpack_from(endian + "d" * dims, buf, offset)
                points.append((vals[0], vals[1]))
                offset += 8 * dims
        return offset
    if base in (4, 5, 6, 7):  # Multi* / GeometryCollection
        (n,) = struct.unpack_from(endian + "I", buf, offset)
        offset += 4
        for _ in range(n):
            offset = _wkb_points(buf, offset, points)
        return offset
    raise ValueError("Nepodporovaný typ WKB geometrie: %d" % gtype)


def geom_center(blob):
    """Stred geometrie z GPKG blobu (stred obálky), alebo None."""
    if blob is None or len(blob) < 8 or blob[0:2] != b"GP":
        return None
    flags = blob[3]
    endian = "<" if flags & 0x01 else ">"
    env_code = (flags >> 1) & 0x07
    env_counts = {0: 0, 1: 4, 2: 6, 3: 6, 4: 8}
    if env_code not in env_counts:
        return None
    n_env = env_counts[env_code]
    header_len = 8 + 8 * n_env
    if n_env >= 4:
        minx, maxx, miny, maxy = struct.unpack_from(endian + "dddd", blob, 8)
        return ((minx + maxx) / 2.0, (miny + maxy) / 2.0)
    # bez obálky – prejdeme vrcholy WKB
    points = []
    try:
        _wkb_points(blob, header_len, points)
    except Exception:
        return None
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


def geom_bounds(blob):
    """(minx, maxx, miny, maxy) z GPKG blobu, alebo None."""
    if blob is None or len(blob) < 8 or blob[0:2] != b"GP":
        return None
    flags = blob[3]
    endian = "<" if flags & 0x01 else ">"
    env_code = (flags >> 1) & 0x07
    env_counts = {0: 0, 1: 4, 2: 6, 3: 6, 4: 8}
    if env_code not in env_counts:
        return None
    n_env = env_counts[env_code]
    if n_env >= 4:
        return struct.unpack_from(endian + "dddd", blob, 8)
    points = []
    try:
        _wkb_points(blob, 8, points)
    except Exception:
        return None
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), max(xs), min(ys), max(ys))


def register_gpkg_functions(con):
    """GPKG rtree triggre volajú ST_* funkcie, ktoré čisté sqlite3 nemá."""
    def st_is_empty(blob):
        if blob is None:
            return None
        return 1 if (len(blob) > 3 and blob[3] & 0x10) else 0

    def bound(idx):
        def f(blob):
            b = geom_bounds(blob)
            return None if b is None else b[idx]
        return f

    con.create_function("ST_IsEmpty", 1, st_is_empty)
    con.create_function("ST_MinX", 1, bound(0))
    con.create_function("ST_MaxX", 1, bound(1))
    con.create_function("ST_MinY", 1, bound(2))
    con.create_function("ST_MaxY", 1, bound(3))


# ----------------------------------------------------------------------
# Pomocné funkcie
# ----------------------------------------------------------------------

def is_empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def num(v):
    return 0 if v is None else v


def load_mapovatelia(path):
    """Načíta skuev_mapovatel.txt -> dict {'SKUEV0903': 'Meno Priezvisko'}."""
    result = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if "\t" in line:
                # skuev, mapovatel, [mapovatelOK, daphneOK, sopOK] – meno je
                # len druhý stĺpec, dátumy za ním doň nepatria
                parts = line.split("\t")[:2]
            else:
                parts = re.split(r"\s{2,}| ", line, maxsplit=1)
            if len(parts) != 2:
                continue
            key, name = parts[0].strip().upper(), parts[1].strip()
            if re.fullmatch(r"SKUEV\d{4}", key) and name:
                result[key] = name
    return result


def load_kod_mapping(path):
    """Načíta prevodník kod_2023 -> kod_2002 (TSV s hlavičkou).

    Vráti dict {'LKP1': ['Lk1', ...]} – kľúč veľkými písmenami,
    hodnoty v poradí zo súboru bez duplikátov.
    """
    result = {}
    with open(path, encoding="utf-8-sig") as f:
        f.readline()  # hlavička: ID  kod_2002  nazov_2002  kod_2023  nazov_2023
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4:
                continue
            k2002, k2023 = parts[1].strip(), parts[3].strip()
            if not k2002 or not k2023:
                continue
            vals = result.setdefault(k2023.upper(), [])
            if k2002 not in vals:
                vals.append(k2002)
    return result


def is_no_species_polygon(biotopy_rows):
    """True, ak biotopy z NO_SPECIES_CODES pokrývajú polygón na 100 %.

    Pokryvnosti záznamov s rovnakým kódom sa sčítajú; nevyplnená alebo
    nečíselná [biotop_pokryv] sa počíta ako 0.
    """
    total = 0.0
    for b in biotopy_rows:
        if is_empty(b["biotop_cislo_new"]):
            continue
        if b["biotop_cislo_new"].strip().upper() not in NO_SPECIES_CODES:
            continue
        try:
            total += float(b["biotop_pokryv"])
        except (TypeError, ValueError):
            pass
    return total >= 100


def resolve_multi_kod(candidates):
    """Vyberie [kod_2023], keď má kód 2002 viac možností.

    Pravidlo: z kandidátov končiacich písmenom (napr. LKP03a, LKP03b) sa
    odstráni koncové písmeno a ak všetky vedú na jeden spoločný základ
    (LKP03), vráti sa tento základ. Kandidáti končiaci číslom sa ignorujú.
    Ak sa nedá jednoznačne určiť, vráti None.
    """
    bases = set()
    for c in candidates:
        if re.search(r"[A-Za-z]$", c):
            bases.add(re.sub(r"[A-Za-z]+$", "", c))
    return next(iter(bases)) if len(bases) == 1 else None


def species_key(name):
    """Kľúč latinského názvu na porovnanie bez ohľadu na zápis.

    Vynechá sa '(E3...', 'agg.', 'sp.' a 'spec. div.'. Medzery a pomlčky sa
    zahadzujú, lebo katalóg je extrahovaný z PDF a má v názvoch rozdelené slová
    ('Spirodela poly rhiza', 'Capsella bursa- -pastoris').
    """
    name = re.sub(r"\s*\(.*$", "", name.strip())
    name = re.sub(r"\s+(agg\.|sp\.|spec\. div\.)$", "", name)
    return re.sub(r"[\s-]+", "", name).lower()


def species_keys(name, groups):
    """Všetky kľúče, pod ktorými sa druh z terénu hľadá v katalógu.

    Poddruh sa hľadá aj ako druh a druh aj ako agregát, do ktorého patrí.
    """
    keys = {species_key(name)}
    m = re.match(r"(\S+\s+\S+)\s+(subsp|ssp|var|f)\.", name.strip())
    if m:
        keys.add(species_key(m.group(1)))
    for k in list(keys):
        keys |= groups.get(k, set())
    return keys


def load_catalog_flagged(path):
    """Kódy Katalógu 2023 (veľkými písmenami) s príznakom národného
    významu alebo s kódom Natura 2000 (botany_app.sqlite)."""
    import json
    if not os.path.isfile(path):
        raise OSError("súbor neexistuje")
    con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    try:
        rows = con.execute("SELECT code, details_json FROM biotopes "
                           "WHERE source = 'katalog'").fetchall()
    finally:
        con.close()
    if not rows:
        raise ValueError("tabuľka biotopes nemá záznamy Katalógu 2023")
    result = set()
    for code, details in rows:
        d = json.loads(details or "{}")
        if d.get("national") or d.get("natura_code"):
            result.add(code.strip().upper())
    return result


def load_decree_codes(path, kod_mapping):
    """Kódy 2023 (veľkými písmenami), ktorých niektorý kód 2002 z prevodníka
    (kod_mapping) je v prílohe č. 1 vyhlášky 170/2021 Z. z. (časť A aj B)."""
    decree = set()
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2 and parts[0].strip() in ("A", "B"):
                decree.add(re.sub(r"\s+", "", parts[1]).upper())
    if not decree:
        raise ValueError("súbor neobsahuje žiadne kódy biotopov")
    return {k2023 for k2023, olds in kod_mapping.items()
            if any(re.sub(r"\s+", "", o).upper() in decree for o in olds)}


def load_important_biotopes(botany_path, decree_path, kod_mapping):
    """Biotopy národného/európskeho významu = príznak v Katalógu 2023
    a zároveň oporu vo vyhláške 170/2021 (cez kód 2002)."""
    return ((load_catalog_flagged(botany_path)
             & load_decree_codes(decree_path, kod_mapping))
            | EXTRA_IMPORTANT)


def typ_from_biotopes(codes, important):
    """'A' ak je medzi kódmi nelesný biotop národného/európskeho významu, inak 'B'."""
    for kod in codes:
        k = "" if is_empty(kod) else str(kod).strip().upper()
        if k and not k.startswith("LES") and k in important:
            return "A"
    return "B"


def load_diag_species(path):
    """Načíta diagnostické druhy biotopov z Katalógu biotopov 2023 (len čítanie).

    Vráti (diag, groups):
      diag   = {'LKP01': {kľúč druhu: {etáže}}} – kód veľkými písmenami,
               None medzi etážami = druh platí v ľubovoľnej etáži
      groups = {kľúč taxónu: {kľúče agregátov, do ktorých patrí}}
    """
    import pyodbc  # len tu – bez ovládača validácia beží ďalej bez dopĺňania

    con = pyodbc.connect(
        r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=%s;ReadOnly=1" % path,
        readonly=True)
    try:
        cur = con.cursor()
        diag = {}
        last = None
        # rola 'Diagnostický' aj 'Diagnostický a dominantný'
        for code, name, stratum in cur.execute(
                "SELECT b.BiotopCode, s.SpeciesName, bs.Stratum "
                "FROM ((tblBiotopSpecies AS bs "
                "INNER JOIN tblBiotop AS b ON b.BiotopID = bs.BiotopID) "
                "INNER JOIN tblSpecies AS s ON s.SpeciesID = bs.SpeciesID) "
                "INNER JOIN tblSpeciesRole AS r ON r.RoleID = bs.RoleID "
                "WHERE r.RoleName LIKE 'Diagnostick%' "
                "ORDER BY bs.BiotopID, bs.SortOrder").fetchall():
            # 'Alnus incana (E3, E2)' je v katalógu rozdelené na dva záznamy:
            # 'Alnus incana (E3' a 'E2)'
            m = re.fullmatch(r"(E\d)\)", name.strip())
            if m:
                if last is not None:
                    last.add(m.group(1))
                continue
            m = re.search(r"\((E\d)", name)
            last = diag.setdefault(code.strip().upper(), {}).setdefault(
                species_key(name), set())
            last.add(stratum or (m.group(1) if m else None))

        # nadradené kódy (LKP03, VOD01) zdedia druhy svojich podjednotiek
        rows = cur.execute("SELECT BiotopID, BiotopCode, ParentBiotopID "
                           "FROM tblBiotop").fetchall()
        codes = {r[0]: r[1].strip().upper() for r in rows}
        for r in rows:
            if r[2] is None or r[2] not in codes:
                continue
            parent = diag.setdefault(codes[r[2]], {})
            for key, strata in diag.get(codes[r[0]], {}).items():
                parent.setdefault(key, set()).update(strata)

        groups = {}
        for group, taxa in cur.execute(
                "SELECT GroupName, IncludedTaxaFull FROM tblTaxonomickaSkupina "
                "WHERE IncludedTaxaFull IS NOT NULL").fetchall():
            for taxon in taxa.split(";"):
                if taxon.strip():
                    groups.setdefault(species_key(taxon), set()).add(species_key(group))
    finally:
        con.close()
    return diag, groups


def minority_biotopes(covers):
    """Menšinové biotopy komplexu z {kód: pokryvnosť}, zoradené podľa kódu.

    Sú to tie s pokryvnosťou nižšou ako najvyššia v komplexe; ak majú všetky
    rovnakú pokryvnosť, menšinový nie je žiadny a vrátia sa všetky.
    """
    top = max(covers.values())
    return sorted(k for k, v in covers.items() if v < top) or sorted(covers)


def find_kbx_fills(rows, covers, diag, groups):
    """Vyberie druhy polygónu, ktorým sa doplní [kod_kbx] -> {kód: [záznamy]}.

    Berú sa záznamy tblHabDruhy bez [kod_kbx], ktorých druh je diagnostický
    pre menšinový biotop v rovnakej etáži, ako uvádza katalóg. Druh diagnostický
    aj pre iný biotop komplexu sa nepoužije – biotopy od seba neodlišuje.
    """
    result = {}
    for kod in minority_biotopes(covers):
        species = diag.get(kod.upper(), {})
        others = [diag.get(k.upper(), {}) for k in covers if k != kod]
        for r in rows:
            if is_empty(r["NAZOV_LAT"]) or not is_empty(r["kod_kbx"]):
                continue
            keys = species_keys(r["NAZOV_LAT"], groups)
            strata = set().union(*(species[k] for k in keys if k in species))
            if not strata:
                continue
            etaz = "" if is_empty(r["etaz"]) else r["etaz"].strip().upper()
            if etaz and None not in strata and etaz not in strata:
                continue
            if any(keys & other.keys() for other in others):
                continue
            result.setdefault(kod, []).append(r)
    return result


def plan_dedup(rows, key_cols, value_cols, zero_empty=()):
    """Nájde duplicitné záznamy (zhodné key_cols) a navrhne ich zlúčenie.

    rows: záznamy s kľúčom 'fid' (sqlite3.Row alebo dict). Kľúč sa porovnáva
    bez ohľadu na veľkosť písmen a medzery; záznamy s prázdnym kľúčom sa
    preskočia. Stĺpce v zero_empty majú predvolenú hodnotu 0 = nevyplnené.

    Vráti (merges, conflicts):
      merges    – [(key, keep, drop, fill)]: záznamy drop sa zmažú, do keep
                  sa zapíšu hodnoty fill {stĺpec: hodnota} (doplnené prázdne
                  stĺpce). Ponechá sa záznam s najviac vyplnenými stĺpcami,
                  pri zhode najnižší fid.
      conflicts – [(key, rows, diff_cols)]: skupiny, kde majú duplicity
                  rozdielne vyplnené hodnoty. Takéto záznamy sa nezlučujú
                  (zlúčia sa len navzájom úplne zhodné záznamy), iba sa
                  reportujú.
    """
    def empty(r, c):
        if is_empty(r[c]):
            return True
        if c in zero_empty:
            try:
                return float(r[c]) == 0
            except (TypeError, ValueError):
                return False
        return False

    def norm(v):
        if isinstance(v, str):
            v = v.strip()
            try:
                return float(v.replace(",", "."))
            except ValueError:
                return v.casefold()
        if isinstance(v, (int, float)):
            return float(v)
        return v

    def filled_values(r):
        return tuple(None if empty(r, c) else norm(r[c]) for c in value_cols)

    def relevance(r):
        return (sum(1 for c in value_cols if not empty(r, c)), -r["fid"])

    def merge(key, group):
        keep = max(group, key=relevance)
        drop = sorted((r for r in group if r["fid"] != keep["fid"]),
                      key=relevance, reverse=True)
        fill = {}
        for c in value_cols:
            if empty(keep, c):
                others = [r[c] for r in drop if not empty(r, c)]
                if others:
                    fill[c] = others[0]
        return (key, keep, drop, fill)

    groups = {}
    for r in sorted(rows, key=lambda x: x["fid"]):
        if any(is_empty(r[c]) for c in key_cols):
            continue
        key = tuple(str(r[c]).strip().upper() for c in key_cols)
        groups.setdefault(key, []).append(r)

    def natural(item):  # RECORDID 46 pred 206
        return tuple((0, int(k), "") if k.isdigit() else (1, 0, k) for k in item[0])

    merges, conflicts = [], []
    for key, group in sorted(groups.items(), key=natural):
        if len(group) < 2:
            continue
        diff_cols = [c for c in value_cols
                     if len({norm(r[c]) for r in group if not empty(r, c)}) > 1]
        if not diff_cols:
            merges.append(merge(key, group))
            continue
        conflicts.append((key, group, diff_cols))
        same = {}
        for r in group:
            same.setdefault(filled_values(r), []).append(r)
        for sub in same.values():
            if len(sub) > 1:
                merges.append(merge(key, sub))
    return merges, conflicts


def ask_skuev():
    raw = (sys.argv[1] if len(sys.argv) > 1
           else input("Zadaj kód územia SKUEV (napr. SKUEV0903): ")).strip().upper()
    if re.fullmatch(r"\d{4}", raw):
        raw = "SKUEV" + raw
    if not re.fullmatch(r"SKUEV\d{4}", raw):
        sys.exit("Neplatný kód '%s' – očakávam tvar SKUEV#### (napr. SKUEV0903)." % raw)
    return raw


def find_gpkg(skuev):
    """Nájde GPKG len vo veľkopísmenovom priečinku SKUEV#### (nie 'skuev...')."""
    try:
        dir_names = os.listdir(CLOUD_DIR)
    except OSError as e:
        sys.exit("Priečinok %s sa nedá čítať: %s" % (CLOUD_DIR, e))
    if skuev not in dir_names:  # presné porovnanie – vyžaduje veľké SKUEV
        sys.exit("Priečinok %s neexistuje v %s (malé 'skuev...' sa ignoruje)."
                 % (skuev, CLOUD_DIR))
    folder = os.path.join(CLOUD_DIR, skuev)
    path = os.path.join(folder, GPKG_NAME)
    if os.path.isfile(path):
        return path
    fallback = os.path.join(folder, skuev + ".gpkg")
    if os.path.isfile(fallback):
        print("Upozornenie: %s neexistuje, použijem %s." % (GPKG_NAME, fallback))
        return fallback
    sys.exit("V priečinku %s som nenašiel %s ani %s.gpkg." % (folder, GPKG_NAME, skuev))


# ----------------------------------------------------------------------
# Nahratie do QFieldCloud
# ----------------------------------------------------------------------

def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def checkpoint_gpkg(path):
    """Zapíše prípadný -wal do GPKG, aby nahratý súbor obsahoval všetky zmeny.
    Vráti False, ak -wal ostal neprázdny (súbor má otvorený napr. QGIS)."""
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    wal = path + "-wal"
    return not (os.path.exists(wal) and os.path.getsize(wal) > 0)


def local_versions(gpkg, size):
    """MD5 lokálnych verzií GPKG v priečinku (záloha validácie, .bak zo
    sťahovania...) s danou veľkosťou -> {md5: názov súboru}."""
    folder = os.path.dirname(gpkg)
    paths = set(glob.glob(os.path.join(folder, "*.gpkg")))
    paths |= set(glob.glob(os.path.join(folder, "*.gpkg.bak")))
    result = {}
    for p in sorted(paths):
        if os.path.abspath(p) == os.path.abspath(gpkg):
            continue
        try:
            if os.path.getsize(p) != size:
                continue
            result.setdefault(md5_of(p), os.path.basename(p))
        except OSError:
            continue
    return result


def upload_to_cloud(skuev, gpkg, backup, n_errors):
    """Opýta sa na nahratie zapísaných zmien a po kontrole verzie na cloude
    nahrá GPKG do projektu skuev v QFieldCloud."""
    print("\n" + "=" * 64)
    if not checkpoint_gpkg(gpkg):
        print("QFieldCloud: %s-wal nie je prázdny (GPKG je otvorený napr. v QGIS) "
              "– zatvor ho a nahraj zmeny neskôr. Nič sa nenahralo." % GPKG_NAME)
        return
    local_md5 = md5_of(gpkg)
    backup_md5 = md5_of(backup)
    if local_md5 == backup_md5:
        print("QFieldCloud: validácia do GPKG nič nezapísala – nie je čo nahrať.")
        return
    if not sys.stdin or not sys.stdin.isatty():
        print("QFieldCloud: skript nebeží v konzole – zmeny sa nenahrali.")
        return
    otazka = "Nahrať zapísané zmeny %s do QFieldCloud (projekt %s)%s? [yes/no]: " % (
        os.path.basename(gpkg), skuev,
        " – report má %d chýb" % n_errors if n_errors else "")
    try:
        answer = input(otazka).strip().lower()
    except EOFError:            # vstup nie je k dispozícii -> ako „nie“
        answer = ""
    if answer not in ("yes", "y", "ok", "a", "ano", "áno"):
        print("Nenahrané.")
        return

    try:
        from dotenv import load_dotenv
        from qfieldcloud_sdk.sdk import Client, FileTransferType
    except ImportError as e:
        print("QFieldCloud: chýba balík (%s) – pip install qfieldcloud-sdk "
              "python-dotenv. Nič sa nenahralo." % e)
        return
    load_dotenv(os.path.join(SCRIPT_DIR, ".env"))
    user = os.environ.get("QFIELDCLOUD_USERNAME", "")
    password = os.environ.get("QFIELDCLOUD_PASSWORD", "")
    if not user or not password:
        print("QFieldCloud: v .env chýba QFIELDCLOUD_USERNAME / QFIELDCLOUD_PASSWORD. "
              "Nič sa nenahralo.")
        return

    remote_name = os.path.basename(gpkg)
    try:
        print("Prihlasujem sa do QFieldCloud ako %s..." % user)
        client = Client(url=QFC_API_URL)
        client.login(user, password)
        project = None
        for proj in client.list_projects():
            if proj["name"] == skuev and (project is None or proj["owner"] == user):
                project = proj
        if project is None:
            print("QFieldCloud: projekt %s neexistuje. Nič sa nenahralo." % skuev)
            return

        # ---- kontrola verzie na cloude ----
        def cloud_file():
            return next((f for f in client.list_remote_files(project["id"])
                         if f["name"].replace("\\", "/") == remote_name), None)

        remote = cloud_file()
        if remote is None:
            print("QFieldCloud: v projekte %s nie je %s. Nič sa nenahralo."
                  % (skuev, remote_name))
            return
        cloud_md5 = remote.get("md5sum")
        last = project.get("data_last_updated_at") or remote.get("last_modified") or "?"
        if cloud_md5 == local_md5:
            print("QFieldCloud: na cloude už je táto verzia – nie je čo nahrať.")
            return
        if cloud_md5 == backup_md5:
            print("QFieldCloud: verzia na cloude = GPKG pred validáciou – na cloude nie "
                  "je nič nové.")
        else:
            known = local_versions(gpkg, remote.get("size"))
            if cloud_md5 not in known:
                print("QFieldCloud: NENAHRANÉ – na cloude je verzia %s, ktorá lokálne nie je "
                      "(cloud zmenený %s; pravdepodobne nová synchronizácia z terénu).\n"
                      "  Stiahni ju (python 02_sync_changed_gpkg.py %s) a spusti validáciu "
                      "znova, inak by sa tieto zmeny prepísali."
                      % (remote_name, last, skuev))
                return
            print("QFieldCloud: verzia na cloude = staršia lokálna verzia %s – lokálny "
                  "GPKG je novší, na cloude nie je nič nové." % known[cloud_md5])

        # ---- nahratie ----
        size_mb = os.path.getsize(gpkg) / 1048576
        print("Nahrávam %s (%.1f MB)..." % (remote_name, size_mb), end=" ", flush=True)
        client.upload_file(project["id"], FileTransferType.PROJECT,
                           Path(gpkg), Path(remote_name), show_progress=False)
        remote = cloud_file()
        if remote is not None and remote.get("md5sum") == local_md5:
            print("hotovo, MD5 na cloude sa zhoduje.")
        else:
            print("nahraté, ale MD5 na cloude sa nezhoduje s lokálnym – skontroluj "
                  "projekt v QFieldCloud.")
    except Exception as e:
        print("\nQFieldCloud: chyba – %s: %s" % (type(e).__name__, e))


# ----------------------------------------------------------------------
# Hlavná logika
# ----------------------------------------------------------------------

def main():
    skuev = ask_skuev()
    gpkg = find_gpkg(skuev)

    mapovatelia = load_mapovatelia(MAPOVATEL_FILE)
    mapovatel = mapovatelia.get(skuev)

    errors = {}    # chybové hlásenia: kategória -> [polygón / detail]
    warnings = []  # varovania
    fixes = []     # vykonané opravy

    def add_error(category, item):
        errors.setdefault(category, []).append(item)

    # záloha pred zápisom
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = os.path.splitext(gpkg)[0] + "_backup_" + stamp + ".gpkg"
    shutil.copy2(gpkg, backup)
    print("Záloha vytvorená: %s" % backup)

    con = sqlite3.connect(gpkg)
    register_gpkg_functions(con)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    hlavna = cur.execute(
        "SELECT fid, geom, KOD_UEV, polygon_id, polygon_id_form, RECORDID, datum,"
        "       hlavny_mapovatel,"
        "       e0, e1, e2, e3, typ_polygon FROM tblHabHlavna"
    ).fetchall()

    # ---------- 0. duplicitné záznamy v tblHabDruhy ----------
    # [fkRECORDID] + [KOD] + [etaz] musia byť unikátne (druh v inej etáži
    # duplicita nie je). Duplicity sa zlúčia do jedného záznamu tak, aby sa
    # nestratila žiadna vyplnená hodnota:
    #   - ponechá sa záznam s najvyššou [POKRYVNOST], pri zhode s najviac
    #     vyplnenými stĺpcami, potom najnižší fid
    #   - [pokryvnost_perc] = najvyššia vyplnená hodnota (0 = nevyplnené)
    #   - ostatné prázdne stĺpce sa doplnia zo zlúčených záznamov; rozdielne
    #     vyplnené hodnoty ostanú z ponechaného záznamu a vypíše sa varovanie
    #   - záznamy s rozdielnym vyplneným [kod_kbx] sa nezlučujú (varovanie)
    druhy_cols = [r["name"] for r in
                  cur.execute("PRAGMA table_info(tblHabDruhy)").fetchall()
                  if r["name"].lower() != "fid"]

    def pokryvnost_rank(r):
        v = "" if is_empty(r["POKRYVNOST"]) else str(r["POKRYVNOST"]).strip().lower()
        return POKRYVNOST_ORDER.index(v) if v in POKRYVNOST_ORDER else (-1 if not v else None)

    def perc_value(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    def druh_empty(r, c):
        # [pokryvnost_perc] má predvolenú hodnotu 0 = nevyplnené
        return is_empty(r[c]) or (c == "pokryvnost_perc" and perc_value(r[c]) == 0)

    def druh_relevance(r):
        filled = sum(1 for c in druhy_cols if not druh_empty(r, c))
        return (pokryvnost_rank(r), filled, -r["fid"])

    druhy_groups = {}
    for r in cur.execute("SELECT * FROM tblHabDruhy ORDER BY fid").fetchall():
        if is_empty(r["fkRECORDID"]) or is_empty(r["KOD"]):
            continue
        etaz = "" if is_empty(r["etaz"]) else r["etaz"].strip().upper()
        druhy_groups.setdefault((str(r["fkRECORDID"]), str(r["KOD"]).strip(), etaz),
                                []).append(r)

    def kbx_of(r):
        return "" if is_empty(r["kod_kbx"]) else r["kod_kbx"].strip().upper()

    # rozdielne vyplnené [kod_kbx] = druh je diagnostický pre rôzne biotopy
    # komplexu – takéto záznamy sa nezlučujú (zlučujú sa len záznamy s rovnakým
    # [kod_kbx]; záznamy bez neho spolu), vypíše sa varovanie
    druhy_merge = []
    for (rec, kod, etaz), rows in sorted(druhy_groups.items()):
        if len(rows) < 2:
            continue
        name = "RECORDID=%s, druh '%s' (KOD=%s) [etaz]='%s'" % (
            rec, rows[0]["NAZOV_LAT"], kod, etaz)
        kbx_values = {kbx_of(rr) for rr in rows} - {""}
        if len(kbx_values) < 2:
            druhy_merge.append((name, rows))
            continue
        warnings.append("tblHabDruhy: %s: duplicity majú rozdielne [kod_kbx] (%s) – "
                        "ponechané ako samostatné záznamy, skontrolovať (%s)."
                        % (name, ", ".join(sorted(kbx_values)),
                           "; ".join("fid=%s [POKRYVNOST]=%s [kod_kbx]=%s"
                                     % (rr["fid"], rr["POKRYVNOST"], rr["kod_kbx"])
                                     for rr in rows)))
        by_kbx = {}
        for rr in rows:
            by_kbx.setdefault(kbx_of(rr), []).append(rr)
        for kbx, sub in sorted(by_kbx.items()):
            if len(sub) > 1:
                druhy_merge.append(("%s [kod_kbx]='%s'" % (name, kbx), sub))

    for name, rows in druhy_merge:
        diff_cols = [c for c in druhy_cols
                     if c != "etaz" and len({rr[c] for rr in rows}) > 1]
        rozdiely = "; ".join("fid=%s %s" % (rr["fid"], ", ".join(
            "[%s]=%s" % (c, rr[c]) for c in diff_cols)) for rr in rows)
        # neznáma hodnota [POKRYVNOST] sa nedá porovnať – len report
        if any(pokryvnost_rank(rr) is None for rr in rows):
            add_error("tblHabDruhy: duplicitný druh v etáži, [POKRYVNOST] mimo "
                      "stupnice %s – zlúčiť ručne" % "/".join(POKRYVNOST_ORDER),
                      "%s: %s" % (name, rozdiely))
            continue
        keep = max(rows, key=druh_relevance)
        drop = sorted((rr for rr in rows if rr["fid"] != keep["fid"]),
                      key=druh_relevance, reverse=True)
        merged = {}
        conflicts = []
        for c in druhy_cols:
            if c in ("POKRYVNOST", "etaz"):
                continue
            others = [rr[c] for rr in drop if not druh_empty(rr, c)]
            if not others:
                continue
            if c == "pokryvnost_perc":
                best = max(others + ([] if druh_empty(keep, c) else [keep[c]]),
                           key=perc_value)
                if druh_empty(keep, c) or perc_value(best) > perc_value(keep[c]):
                    merged[c] = best
            else:
                if druh_empty(keep, c):
                    merged[c] = others[0]
                # [kod_kbx] sa porovnáva bez ohľadu na veľkosť písmen a medzery
                norm = ((lambda v: str(v).strip().upper()) if c == "kod_kbx"
                        else (lambda v: v))
                if any(norm(v) != norm(merged.get(c, keep[c])) for v in others):
                    conflicts.append(c)
        if merged:
            cur.execute("UPDATE tblHabDruhy SET %s WHERE fid = ?"
                        % ", ".join('"%s" = ?' % c for c in merged),
                        list(merged.values()) + [keep["fid"]])
        cur.executemany("DELETE FROM tblHabDruhy WHERE fid = ?",
                        [(rr["fid"],) for rr in drop])
        fixes.append("tblHabDruhy: %s: zlúčených %d duplicitných záznamov do "
                     "fid=%s%s%s."
                     % (name, len(drop), keep["fid"],
                        " ([POKRYVNOST]='%s')" % keep["POKRYVNOST"]
                        if "POKRYVNOST" in diff_cols else "",
                        ", doplnené: %s" % ", ".join("[%s]" % c for c in merged)
                        if merged else ""))
        if conflicts:
            warnings.append("tblHabDruhy: %s: duplicity mali rozdielne hodnoty – "
                            "ponechané %s, skontrolovať (%s)."
                            % (name, ", ".join("[%s]=%s" % (c, merged.get(c, keep[c]))
                                               for c in conflicts), rozdiely))

    # ---------- 0b. duplicitné záznamy v tblHabBiotopy ----------
    # [fkRECORDID] + [biotop_cislo_new] + [biotop_pokryv] musia byť unikátne;
    # ponechá sa záznam s najviac informáciami (má opatrenia, najviac
    # vyplnených stĺpcov), pri zhode najnižší fid
    opatrenia_count = {}
    for r in cur.execute("SELECT fkHabBiotopyID FROM tblHabBiotopyOpatrenia "
                         "WHERE fkHabBiotopyID IS NOT NULL"):
        opatrenia_count[r[0]] = opatrenia_count.get(r[0], 0) + 1
    bio_groups = {}
    for r in cur.execute("SELECT * FROM tblHabBiotopy ORDER BY fid").fetchall():
        if is_empty(r["fkRECORDID"]) or is_empty(r["biotop_cislo_new"]):
            continue
        key = (str(r["fkRECORDID"]), r["biotop_cislo_new"].strip().upper(),
               r["biotop_pokryv"])
        bio_groups.setdefault(key, []).append(r)

    def biotop_relevance(r):
        filled = sum(1 for c in r.keys() if c != "fid" and not is_empty(r[c]))
        return (opatrenia_count.get(r["id"], 0) > 0, filled, -r["fid"])

    for (rec, kod, pokryv), rows in bio_groups.items():
        if len(rows) < 2:
            continue
        keep = max(rows, key=biotop_relevance)
        drop = sorted((r for r in rows if r["fid"] != keep["fid"]),
                      key=biotop_relevance, reverse=True)
        # prázdne hodnoty ponechaného záznamu sa doplnia zo zmazaných
        # (z najrelevantnejšieho); rozdielne vyplnené hodnoty sa nemenia
        merged = {}
        conflicts = []
        for c in keep.keys():
            if c == "fid":
                continue
            others = [r[c] for r in drop if not is_empty(r[c])]
            if is_empty(keep[c]):
                if others:
                    merged[c] = others[0]
            # [biotop_cislo_new] sa líši len veľkosťou písmen/medzerami
            # a opatrenia rôznych [id] sa presúvajú nižšie
            elif (c not in ("id", "biotop_cislo_new")
                  and any(v != keep[c] for v in others)):
                conflicts.append(c)
        if merged:
            cur.execute("UPDATE tblHabBiotopy SET %s WHERE fid = ?"
                        % ", ".join('"%s" = ?' % c for c in merged),
                        list(merged.values()) + [keep["fid"]])
        keep_id = merged.get("id", keep["id"])
        cur.executemany("DELETE FROM tblHabBiotopy WHERE fid = ?",
                        [(r["fid"],) for r in drop])
        # opatrenia zmazaného záznamu s iným [id] sa presunú na ponechaný
        # záznam (ak na pôvodné [id] už neodkazuje žiadny iný biotop)
        moved = 0
        if keep_id is not None:
            for old_id in {r["id"] for r in drop
                           if r["id"] is not None and r["id"] != keep_id}:
                still_used = cur.execute("SELECT 1 FROM tblHabBiotopy WHERE id = ?",
                                         (old_id,)).fetchone()
                if still_used:
                    continue
                moved += cur.execute(
                    "UPDATE tblHabBiotopyOpatrenia SET fkHabBiotopyID = ? "
                    "WHERE fkHabBiotopyID = ?", (keep_id, old_id)).rowcount
        details = ""
        if merged:
            details += ", doplnené: %s" % ", ".join("[%s]" % c for c in merged)
        if moved:
            details += ", presunutých %d opatrení" % moved
        fixes.append("tblHabBiotopy: RECORDID=%s, biotop '%s' [biotop_pokryv]=%s: "
                     "zmazaných %d duplicitných záznamov (ponechaný fid=%s%s)."
                     % (rec, kod, pokryv, len(drop), keep["fid"], details))
        if conflicts:
            warnings.append("tblHabBiotopy: RECORDID=%s, biotop '%s' "
                            "[biotop_pokryv]=%s: duplicity mali rozdielne hodnoty "
                            "v %s – ponechané hodnoty z fid=%s."
                            % (rec, kod, pokryv,
                               ", ".join("[%s]" % c for c in conflicts),
                               keep["fid"]))

    # ---------- 0c/0d. duplicitné záznamy v tblAktivity a tblHabBiotopyOpatrenia ----------
    # tblAktivity: [fkRECORDID] + [Aktivita] musia byť unikátne;
    # tblHabBiotopyOpatrenia: [fkHabBiotopyID] + [kod_opatrenia] (beží až po
    # 0b, lebo zlúčenie biotopov presúva opatrenia a môže vytvoriť duplicity).
    # Duplicity sa zlúčia do záznamu s najviac vyplnenými stĺpcami, jeho
    # prázdne stĺpce sa doplnia zo zmazaných. Ak majú duplicity rozdielne
    # vyplnené hodnoty, nezlučujú sa (zlúčia sa len úplne zhodné) – varovanie.
    biotop_by_id = {}
    for r in cur.execute("SELECT id, fkRECORDID, biotop_cislo_new FROM tblHabBiotopy "
                         "WHERE id IS NOT NULL ORDER BY fid"):
        biotop_by_id.setdefault(r["id"], r)

    def aktivita_name(key):
        return "RECORDID=%s, aktivita '%s'" % key

    def opatrenie_name(key):
        b = biotop_by_id.get(int(key[0])) if key[0].lstrip("-").isdigit() else None
        return "%sbiotop id=%s, opatrenie '%s'" % (
            "RECORDID=%s, biotop '%s', " % (b["fkRECORDID"], b["biotop_cislo_new"])
            if b else "", key[0], key[1])

    for table, key_cols, value_cols, zero_empty, label in (
            ("tblAktivity", ["fkRECORDID", "Aktivita"],
             ["Intenzita", "Perc_Plochy", "Vplyv"], ("Perc_Plochy",), aktivita_name),
            ("tblHabBiotopyOpatrenia", ["fkHabBiotopyID", "kod_opatrenia"],
             ["detailny_opis_opatrenia", "percento_z_plochy_biotopu"],
             ("percento_z_plochy_biotopu",), opatrenie_name)):
        rows = cur.execute("SELECT * FROM %s ORDER BY fid" % table).fetchall()
        merges, conflicts = plan_dedup(rows, key_cols, value_cols, zero_empty)
        for key, keep, drop, fill in merges:
            if fill:
                cur.execute("UPDATE %s SET %s WHERE fid = ?"
                            % (table, ", ".join('"%s" = ?' % c for c in fill)),
                            list(fill.values()) + [keep["fid"]])
            cur.executemany("DELETE FROM %s WHERE fid = ?" % table,
                            [(r["fid"],) for r in drop])
            fixes.append("%s: %s: zmazaných %d duplicitných záznamov (fid=%s), "
                         "ponechaný fid=%s%s."
                         % (table, label(key), len(drop),
                            ", ".join(str(r["fid"]) for r in drop), keep["fid"],
                            ", doplnené: %s" % ", ".join("[%s]" % c for c in fill)
                            if fill else ""))
        for key, group, diff_cols in conflicts:
            warnings.append("%s: %s: duplicity majú rozdielne hodnoty v %s – "
                            "ponechané ako samostatné záznamy, skontrolovať (%s)."
                            % (table, label(key),
                               ", ".join("[%s]" % c for c in diff_cols),
                               "; ".join("fid=%s %s" % (r["fid"], ", ".join(
                                   "[%s]=%s" % (c, r[c]) for c in diff_cols))
                                   for r in group)))

    druhy = cur.execute("SELECT fid, fkRECORDID, etaz, kod_kbx, NAZOV_LAT, KOD "
                        "FROM tblHabDruhy").fetchall()
    biotopy = cur.execute("SELECT * FROM tblHabBiotopy").fetchall()
    aktivity = cur.execute("SELECT fkRECORDID FROM tblAktivity").fetchall()
    opatrenia = cur.execute("SELECT fkHabBiotopyID FROM tblHabBiotopyOpatrenia").fetchall()

    # indexy podľa cudzích kľúčov
    etaze_by_rec = {}
    for r in druhy:
        if not is_empty(r["fkRECORDID"]) and not is_empty(r["etaz"]):
            etaze_by_rec.setdefault(str(r["fkRECORDID"]), set()).add(
                r["etaz"].strip().upper())
    biotopy_recs = {str(r["fkRECORDID"]) for r in biotopy if not is_empty(r["fkRECORDID"])}
    biotopy_by_rec = {}
    for r in biotopy:
        if not is_empty(r["fkRECORDID"]):
            biotopy_by_rec.setdefault(str(r["fkRECORDID"]), []).append(r)
    druhy_by_rec = {}
    druhy_kbx_by_rec = {}
    for r in druhy:
        if is_empty(r["fkRECORDID"]):
            continue
        druhy_by_rec.setdefault(str(r["fkRECORDID"]), []).append(r)
        if not is_empty(r["kod_kbx"]):
            druhy_kbx_by_rec.setdefault(str(r["fkRECORDID"]), set()).add(
                r["kod_kbx"].strip().upper())
    aktivity_recs = {str(r["fkRECORDID"]) for r in aktivity if not is_empty(r["fkRECORDID"])}
    druhy_recs = {str(r["fkRECORDID"]) for r in druhy if not is_empty(r["fkRECORDID"])}
    opatrenia_ids = {r["fkHabBiotopyID"] for r in opatrenia if r["fkHabBiotopyID"] is not None}
    # [RECORDID] je kľúč pre podriadené tabuľky – duplicity sa reportujú nižšie
    hlavna_by_recordid = {}
    recordid_dupes = {}
    for r in sorted(hlavna, key=lambda x: x["fid"]):
        if not is_empty(r["RECORDID"]):
            key = str(r["RECORDID"]).strip()
            if key in hlavna_by_recordid:
                recordid_dupes.setdefault(key, [hlavna_by_recordid[key]]).append(r)
            else:
                hlavna_by_recordid[key] = r

    def polyname(row):
        return "RECORDID=%s (fid=%s)" % (row["RECORDID"], row["fid"])

    # Polygón s vyplneným [polygon_id_form] má údaje vedené na polygóne,
    # ktorého [RECORDID] je v tomto poli – kontroly aj opravy prebehnú tam,
    # takže tento polygón sa preskakuje.
    def is_form_copy(row):
        return not is_empty(row["polygon_id_form"])

    skipped_form = [r for r in hlavna if is_form_copy(r)]

    def recordid_of(row):
        return None if is_empty(row["RECORDID"]) else str(row["RECORDID"])

    # ---------- 1a. KOD_UEV = kód územia z parametra ----------
    zle_uev = [r for r in hlavna if r["KOD_UEV"] != skuev]
    if zle_uev:
        cur.execute("UPDATE tblHabHlavna SET KOD_UEV = ? WHERE KOD_UEV IS NOT ?",
                    (skuev, skuev))
        povodne = sorted({"prázdne" if is_empty(r["KOD_UEV"]) else "'%s'" % r["KOD_UEV"]
                          for r in zle_uev})
        fixes.append("[KOD_UEV] nastavený na '%s' (%d záznamov, pôvodne %s): %s."
                     % (skuev, len(zle_uev), ", ".join(povodne),
                        ", ".join(polyname(r) for r in zle_uev)))

    # ---------- 1. datum – doplnenie z najbližšieho polygónu ----------
    centers = {row["fid"]: geom_center(row["geom"]) for row in hlavna}
    dated = [row for row in hlavna
             if not is_empty(row["datum"]) and centers[row["fid"]] is not None]

    for row in hlavna:
        if not is_empty(row["datum"]) or is_form_copy(row):
            continue
        c = centers[row["fid"]]
        if c is None:
            add_error("Prázdny [datum], polygón nemá geometriu – nedá sa doplniť",
                      polyname(row))
            continue
        if not dated:
            add_error("Prázdny [datum], žiadny polygón vo vrstve nemá dátum – "
                      "nedá sa doplniť", polyname(row))
            continue
        best, best_d = None, None
        for other in dated:
            oc = centers[other["fid"]]
            d = math.hypot(c[0] - oc[0], c[1] - oc[1])
            if best_d is None or d < best_d:
                best, best_d = other, d
        cur.execute("UPDATE tblHabHlavna SET datum = ? WHERE fid = ?",
                    (best["datum"], row["fid"]))
        fixes.append("%s: [datum] doplnený na '%s' podľa najbližšieho polygónu "
                     "RECORDID=%s (vzdialenosť ~%.0f m)."
                     % (polyname(row), best["datum"], best["RECORDID"], best_d))

    # ---------- 2. hlavny_mapovatel ----------
    if mapovatel is None:
        add_error("[hlavny_mapovatel] nebol vyplnený",
                  "%s sa nenachádza v %s"
                  % (skuev, os.path.basename(MAPOVATEL_FILE)))
    else:
        cur.execute(
            "UPDATE tblHabHlavna SET hlavny_mapovatel = ? "
            "WHERE hlavny_mapovatel IS NOT ?", (mapovatel, mapovatel))
        if cur.rowcount > 0:
            fixes.append("[hlavny_mapovatel] nastavený na '%s' "
                         "(%d záznamov zmenených)." % (mapovatel, cur.rowcount))

    # ---------- 3. kontroly tblHabHlavna ----------
    try:
        diag_species, species_groups = load_diag_species(CATALOG_ACCDB)
    except Exception as e:
        diag_species = None
        add_error("Katalóg biotopov sa nedá čítať – [kod_kbx] nebol doplnený",
                  "%s: %s" % (CATALOG_ACCDB, e))

    def fill_kod_kbx(row, rec, normal_biotopy):
        """Doplní [kod_kbx] podľa diagnostických druhov menšinového biotopu.

        Vráti None, ak sa niečo doplnilo, inak dôvod na doplnenie do chyby.
        """
        if diag_species is None:
            return "katalóg biotopov nie je dostupný"
        biotopy_kod = [b for b in normal_biotopy if not is_empty(b["biotop_cislo_new"])]
        if any(is_empty(b["biotop_pokryv"]) for b in biotopy_kod):
            return "menšinový biotop sa nedá určiť, chýba [biotop_pokryv]"
        covers = {}
        for b in biotopy_kod:
            kod = b["biotop_cislo_new"].strip()
            covers[kod] = covers.get(kod, 0) + perc_value(b["biotop_pokryv"])
        fills = find_kbx_fills(druhy_by_rec.get(rec, []), covers,
                               diag_species, species_groups)
        if not fills:
            return ("v polygóne nie je diagnostický druh pre %s"
                    % ", ".join(minority_biotopes(covers)))
        for kod, rows in sorted(fills.items()):
            cur.executemany("UPDATE tblHabDruhy SET kod_kbx = ? WHERE fid = ?",
                            [(kod, r["fid"]) for r in rows])
            druhy_kbx_by_rec.setdefault(rec, set()).add(kod.upper())
            fixes.append("tblHabDruhy: %s: [kod_kbx] doplnený na '%s' (pokryvnosť "
                         "biotopu %g) pre diagnostické druhy katalógu (%d): %s."
                         % (polyname(row), kod, covers[kod], len(rows),
                            ", ".join("%s [%s]" % (r["NAZOV_LAT"].strip(), r["etaz"])
                                      for r in rows)))
        return None

    def check_kbx(row, rec, rec_biotopy, linked_src=None):
        """Komplex biotopov: aspoň jeden druh polygónu musí mať [kod_kbx]
        z [biotop_cislo_new]; ak nemá, doplní sa podľa katalógu.

        linked_src = zdrojový polygón ([polygon_id_form]) – vtedy sa
        nenájdený diagnostický druh hlási iba ako varovanie, lebo export
        k vlastným druhom pridá aj druhy zdroja, ktoré sa kontrolujú tam.
        """
        name = polyname(row)
        # biotopy z KBX_EXEMPT_CODES sa v komplexe
        # nepočítajú, takže 1 biotop + výnimka nevyžaduje [kod_kbx]
        normal_biotopy = [b for b in rec_biotopy
                          if is_empty(b["biotop_cislo_new"])
                          or b["biotop_cislo_new"].strip().upper()
                          not in KBX_EXEMPT_CODES]
        if not (len(rec_biotopy) > 1 and len(normal_biotopy) > 1):
            return
        allowed_kbx = {b["biotop_cislo_new"].strip().upper()
                       for b in normal_biotopy
                       if not is_empty(b["biotop_cislo_new"])}
        have_kbx = druhy_kbx_by_rec.get(rec, set())
        if not allowed_kbx:
            if linked_src is None:
                add_error("Typ 'A' s viacerými biotopmi, žiadny nemá "
                          "[biotop_cislo_new] pre kontrolu [kod_kbx]", name)
            return
        if have_kbx & allowed_kbx:
            return
        dovod = fill_kod_kbx(row, rec, normal_biotopy)
        if not dovod:
            return
        if linked_src is None:
            add_error("Typ 'A' s viacerými biotopmi, žiadny druh "
                      "v tblHabDruhy nemá [kod_kbx] z [biotop_cislo_new] "
                      "(uvedené povolené kódy)",
                      "%s: %s (%s)" % (name, ", ".join(sorted(allowed_kbx)), dovod))
        else:
            warnings.append("tblHabDruhy: %s ([polygon_id_form] -> %s): žiadny "
                            "vlastný druh nemá [kod_kbx] z biotopov %s (%s); "
                            "[kod_kbx] budú mať len druhy prevzaté zo zdroja."
                            % (name, polyname(linked_src),
                               ", ".join(sorted(allowed_kbx)), dovod))

    hlavna_by_pid = {}
    for r in sorted(hlavna, key=lambda x: x["fid"]):
        if not is_empty(r["polygon_id"]):
            hlavna_by_pid.setdefault(str(r["polygon_id"]).strip(), r)

    def form_source(row):
        """Koncový zdrojový polygón odkazu [polygon_id_form] (ako v exportoch:
        RECORDID, inak polygon_id; reťazec odkazov sa sleduje). None, ak
        odkaz nevedie na iný existujúci polygón alebo tvorí cyklus."""
        current, seen = row, {row["fid"]}
        while not is_empty(current["polygon_id_form"]):
            ref = str(current["polygon_id_form"]).strip()
            parent = hlavna_by_recordid.get(ref) or hlavna_by_pid.get(ref)
            if parent is None or parent["fid"] in seen:
                return None
            seen.add(parent["fid"])
            current = parent
        return current if current is not row else None

    def druh_keys(rows):
        """Zoznam druhov ako v exportoch: (KOD, inak NAZOV_LAT; etáž)."""
        return {(str(d["KOD"]).strip() if d["KOD"] is not None
                 else (d["NAZOV_LAT"] or "").strip().lower(),
                 (d["etaz"] or "").strip().upper()) for d in rows}

    # ---------- 2b. [typ_polygon] podľa biotopov ----------
    # 'A' = polygón s nelesným biotopom národného/európskeho významu, inak 'B';
    # polygón s [polygon_id_form] dostane typ zdroja (podľa neho sa riadia aj
    # exporty). Kontroly nižšie už pracujú s novým typom (typ_of).
    try:
        important_biotopes = load_important_biotopes(
            BOTANY_DB, VYHLASKA_FILE, load_kod_mapping(MAPPING_FILE))
    except Exception as e:
        important_biotopes = None
        add_error("Katalóg (botany_app.sqlite), zoznam z vyhlášky 170/2021 alebo "
                  "prevodník kódov sa nedá čítať – [typ_polygon] sa nenastavil "
                  "podľa biotopov", "%s: %s" % (type(e).__name__, e))

    def own_typ(row):
        if important_biotopes is None:   # bez zoznamu ostáva zapísaný typ
            return None if is_empty(row["typ_polygon"]) else row["typ_polygon"].strip().upper()
        rec = recordid_of(row)
        codes = [b["biotop_cislo_new"] for b in biotopy_by_rec.get(rec, [])] if rec else []
        return typ_from_biotopes(codes, important_biotopes)

    typ_by_fid = {}
    typ_changed = collections.Counter()
    typ_fixed = []
    for row in hlavna:
        src = form_source(row) if is_form_copy(row) else None
        new_typ = own_typ(src if src is not None else row)
        typ_by_fid[row["fid"]] = new_typ
        old_typ = "" if is_empty(row["typ_polygon"]) else row["typ_polygon"].strip()
        if new_typ is None or old_typ == new_typ:
            continue
        cur.execute("UPDATE tblHabHlavna SET typ_polygon = ? WHERE fid = ?",
                    (new_typ, row["fid"]))
        typ_changed["%s->%s" % (old_typ or "prázdne", new_typ)] += 1
        typ_fixed.append("%s: '%s' -> '%s'%s"
                         % (polyname(row), old_typ or "prázdne", new_typ,
                            " (podľa %s)" % polyname(src) if src is not None else ""))
    if typ_fixed:
        fixes.append("[typ_polygon] nastavený podľa biotopov (A = nelesný biotop národného "
                     "alebo európskeho významu podľa vyhlášky 170/2021) – %d záznamov "
                     "(%s): %s."
                     % (len(typ_fixed), ", ".join("%s: %d" % kv for kv in
                                                  sorted(typ_changed.items())),
                        "; ".join(typ_fixed)))

    def typ_of(row):
        """Platný [typ_polygon] (po úprave) veľkými písmenami, alebo None."""
        if row["fid"] in typ_by_fid:
            return typ_by_fid[row["fid"]]
        return None if is_empty(row["typ_polygon"]) else row["typ_polygon"].strip().upper()

    # [RECORDID] musí byť jedinečné: je to kľúč pre podriadené tabuľky, cieľ
    # odkazov z [polygon_id_form] aj základ zloženého RECORDID v Access DB
    # (tam je na ňom jedinečný index, takže duplicita = stratený polygón).
    # Nová hodnota vzniká ako max+1, čo pri paralelnom offline mapovaní dvoma
    # zariadeniami môže dať rovnaké číslo.
    for key, rows in sorted(recordid_dupes.items()):
        add_error("Duplicitné [RECORDID] – podriadené záznamy sa priradia "
                  "nesprávne a do Access DB sa vloží len jeden polygón; "
                  "prečíslovať a upraviť aj [fkRECORDID] detí",
                  "RECORDID=%s: fid %s" % (key, ", ".join(str(r["fid"]) for r in rows)))

    for row in hlavna:
        if is_form_copy(row):
            continue
        name = polyname(row)
        rec = recordid_of(row)

        typ = typ_of(row)
        if typ is None:
            add_error("Prázdny [typ_polygon] (povolené 'A'/'B')", name)
        elif typ not in ("A", "B"):
            add_error("Neplatný [typ_polygon] (povolené 'A'/'B')",
                      "%s: '%s'" % (name, row["typ_polygon"]))

        # polygón celý pokrytý biotopom bez diagnostických druhov (VOD15b 100 %):
        # nekontrolujú sa etáže [e0]–[e3] ani druhy v tblHabDruhy
        no_species = rec is not None and is_no_species_polygon(biotopy_by_rec.get(rec, []))

        # e0–e3: rozsah 0–100
        evals = {}
        for i in range(4):
            col = "e%d" % i
            v = row[col]
            evals[i] = v
            if v is None or no_species:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                warnings.append("%s: [%s]='%s' nie je číslo." % (name, col, v))
                evals[i] = None
                continue
            if not (0 <= fv <= 100):
                warnings.append("%s: [%s]=%s je mimo rozsahu 0–100." % (name, col, v))

        if typ == "A" and not no_species and all(evals[i] is None for i in range(4)):
            add_error("Typ 'A' bez vyplnenej etáže [e0]–[e3]", name)

        # eN > 0 -> aspoň jeden druh s etaz='EN' (E0 sa nekontroluje,
        # polygóny typu 'B' tiež nie)
        for i in range(1, 4):
            v = evals[i]
            if typ == "B" or no_species or v is None or num(v) <= 0:
                continue
            etaz_kod = "E%d" % i
            have = etaze_by_rec.get(rec, set()) if rec else set()
            if etaz_kod not in have:
                warnings.append("%s: [e%d]=%s > 0, ale v tblHabDruhy nie je žiadny druh "
                                "s [etaz]='%s'." % (name, i, v, etaz_kod))

        # typ 'A' -> aspoň 1 záznam v biotopoch, aktivitách a druhoch
        if typ == "A":
            if rec is None:
                add_error("Typ 'A' s prázdnym [RECORDID] – nedajú sa overiť "
                          "súvisiace tabuľky", name)
            else:
                if rec not in biotopy_recs:
                    add_error("Typ 'A' bez záznamu v tblHabBiotopy", name)
                if rec not in aktivity_recs:
                    add_error("Typ 'A' bez záznamu v tblAktivity", name)
                if rec not in druhy_recs and not no_species:
                    add_error("Typ 'A' bez záznamu v tblHabDruhy", name)
                check_kbx(row, rec, biotopy_by_rec.get(rec, []))

    # ---------- 3b. [kod_kbx] vlastných druhov polygónov s [polygon_id_form] ----------
    # Export dá polygónu biotopy zdroja (ak ich zdroj nemá, vlastné) a spojí
    # vlastné druhy s druhmi zdroja. Ak sa vlastný zoznam druhov líši od
    # zdrojového, vlastné druhy dostanú [kod_kbx] rovnako ako iné polygóny.
    linked_kbx = 0
    for row in hlavna:
        if not is_form_copy(row):
            continue
        rec = recordid_of(row)
        own = druhy_by_rec.get(rec, []) if rec else []
        src = form_source(row)
        if not own or src is None:
            continue
        if typ_of(src) != "A":
            continue
        src_rec = recordid_of(src)
        if druh_keys(own) == druh_keys(druhy_by_rec.get(src_rec, [])):
            continue
        linked_kbx += 1
        check_kbx(row, rec, biotopy_by_rec.get(src_rec) or biotopy_by_rec.get(rec, []),
                  linked_src=src)

    # ---------- 4. biotop_cislo_new – kontrola a doplnenie biotop_cislo ----------
    biotopy_new_recs = {str(r["fkRECORDID"]) for r in biotopy
                        if not is_empty(r["fkRECORDID"])
                        and not is_empty(r["biotop_cislo_new"])}
    for row in hlavna:
        if is_form_copy(row):
            continue
        name = polyname(row)
        rec = recordid_of(row)
        if rec is None:
            add_error("Prázdny [RECORDID] – nedá sa overiť [biotop_cislo_new] "
                      "v tblHabBiotopy", name)
        elif rec not in biotopy_new_recs:
            add_error("Žiadny záznam v tblHabBiotopy s vyplneným "
                      "[biotop_cislo_new]", name)

    try:
        kod_mapping = load_kod_mapping(MAPPING_FILE)
    except OSError as e:
        kod_mapping = None
        add_error("Prevodník sa nedá čítať – [biotop_cislo] nebol doplnený",
                  "%s: %s" % (os.path.basename(MAPPING_FILE), e))
    if kod_mapping:
        filled = {}     # kod_2023 -> [kod_2002, počet]
        ambiguous = {}  # kod_2023 -> [kandidáti, počet]
        unknown = {}    # kod_2023 -> počet
        for b in biotopy:
            if not is_empty(b["biotop_cislo"]) or is_empty(b["biotop_cislo_new"]):
                continue
            kod = b["biotop_cislo_new"].strip()
            candidates = kod_mapping.get(kod.upper())
            if candidates is None:
                unknown[kod] = unknown.get(kod, 0) + 1
                continue
            if len(candidates) > 1:
                ambiguous.setdefault(kod, [candidates, 0])[1] += 1
                continue
            stary = candidates[0]
            cur.execute("UPDATE tblHabBiotopy SET biotop_cislo = ? "
                        "WHERE fid = ?", (stary, b["fid"]))
            rec = filled.setdefault(kod, [stary, 0])
            rec[1] += 1
        for kod, (stary, n) in sorted(filled.items()):
            fixes.append("tblHabBiotopy: [biotop_cislo] doplnený na '%s' podľa "
                         "[biotop_cislo_new]='%s' (%d záznamov)."
                         % (stary, kod, n))
        for kod, (cands, n) in sorted(ambiguous.items()):
            warnings.append("tblHabBiotopy: [biotop_cislo_new]='%s' má v prevodníku viac "
                            "kódov 2002 (%s) – %d záznamov s prázdnym "
                            "[biotop_cislo] treba doplniť ručne."
                            % (kod, ", ".join(cands), n))
        for kod, n in sorted(unknown.items()):
            warnings.append("tblHabBiotopy: [biotop_cislo_new]='%s' sa v prevodníku "
                            "nenachádza – %d záznamov s prázdnym [biotop_cislo]."
                            % (kod, n))

    # znovu načítať – kontroly nižšie majú vidieť doplnené [biotop_cislo]
    biotopy = cur.execute("SELECT * FROM tblHabBiotopy").fetchall()

    # ---------- 5. kontroly tblHabBiotopy ----------
    # len biotopy s vyplneným číslom (nezačínajúcim na 'X' ani 'Ls')
    # v polygónoch typu 'A'
    hlavna_by_rec = {str(r["RECORDID"]): r for r in hlavna if not is_empty(r["RECORDID"])}
    missing_by_poly = {}  # fid polygónu -> (polygón, [chýbajúce hodnoty po biotopoch])
    for b in biotopy:
        if is_empty(b["biotop_cislo"]):
            continue
        if b["biotop_cislo"].strip().upper().startswith(("X", "LS")):
            continue
        parent = hlavna_by_rec.get(str(b["fkRECORDID"]) if b["fkRECORDID"] is not None else "")
        parent_typ = None if parent is None else typ_of(parent)
        if parent_typ != "A":
            continue
        # biotopy polygónu s vyplneným [polygon_id_form] sa nekontrolujú
        if is_form_copy(parent):
            continue
        # v hláseniach sa uvádza nový kód (ak chýba, kód 2002)
        kod_new = ("" if is_empty(b["biotop_cislo_new"])
                   else b["biotop_cislo_new"].strip())
        kod_show = kod_new or b["biotop_cislo"]
        where = "tblHabBiotopy fid=%s, biotop='%s' (%s)" % (
            b["fid"], kod_show, polyname(parent))

        if is_empty(b["biotop_pokryv"]):
            add_error("Prázdny [biotop_pokryv] v tblHabBiotopy",
                      "%s: biotop '%s' (fid=%s)"
                      % (polyname(parent), kod_show, b["fid"]))
        # kvalita/manažment/vyhliadky sa zbierajú a reportujú raz za polygón
        missing = []
        if not (num(b["kvalita_biotopu_good"]) > 0 or num(b["kvalita_biotopu_bad"]) > 0
                or num(b["kvalita_biotopu_unsiut"]) > 0):
            missing.append("kvalita")
        if not (num(b["manazment_biotopu_vhod"]) > 0 or num(b["manazment_biotopu_nevhod"]) > 0):
            missing.append("manazment")
        if not (num(b["vyhliadky_biotopu_good"]) > 0 or num(b["vyhliadky_biotopu_bad"]) > 0
                or num(b["vyhliadky_biotopu_unsiut"]) > 0):
            missing.append("vyhliadky")
        # kvalita/manažment/vyhliadky a opatrenia sa pri KBX_EXEMPT_CODES
        # a NON_PROTECTED_CODES nereportujú
        if kod_new.upper() in KBX_EXEMPT_CODES | NON_PROTECTED_CODES:
            continue
        if missing:
            missing_by_poly.setdefault(parent["fid"], (parent, []))[1].append(
                "biotop '%s' (fid=%s): %s" % (kod_show, b["fid"], ", ".join(missing)))
        if b["id"] is None or b["id"] not in opatrenia_ids:
            warnings.append("%s: v tblHabBiotopyOpatrenia nie je žiadne opatrenie "
                            "(fkHabBiotopyID=%s)." % (where, b["id"]))

    # vypíšu sa v reporte ako samostatná sekcia
    missing_values = ["%s: %s" % (polyname(parent), "; ".join(items))
                      for parent, items in missing_by_poly.values()]

    con.commit()
    con.close()

    # ---------- report ----------
    lines = []
    lines.append("Validácia %s – %s" % (skuev, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    lines.append("Súbor: %s" % gpkg)
    lines.append("Záloha: %s" % backup)
    lines.append("Nekontrolované polygóny s vyplneným [polygon_id_form]: %d "
                 "(z toho %d s vlastným odlišným zoznamom druhov – kontrolovaný iba [kod_kbx])"
                 % (len(skipped_form), linked_kbx))
    lines.append("")
    lines.append("=== OPRAVY (%d) ===" % len(fixes))
    lines.extend(fixes if fixes else ["(žiadne)"])
    lines.append("")
    # chyby zoskupené podľa kategórie, v kategórii len polygón a potrebný detail
    lines.append("=== CHYBY (%d) ===" % sum(len(v) for v in errors.values()))
    if not errors:
        lines.append("(žiadne)")
    for category, items in errors.items():
        lines.append("")
        lines.append("--- %s (%d) ---" % (category, len(items)))
        lines.extend("  " + item for item in items)
    lines.append("")
    lines.append("=== CHÝBAJÚ HODNOTY BIOTOPU (žiadna nie je nad nulou) (%d) ==="
                 % len(missing_values))
    lines.extend(missing_values if missing_values else ["(žiadne)"])
    lines.append("")
    lines.append("=== VAROVANIA (%d) ===" % len(warnings))
    lines.extend(warnings if warnings else ["(žiadne)"])

    report = "\n".join(lines)
    print("\n" + report)

    report_path = os.path.join(
        os.path.dirname(gpkg),
        "%s_ValidationReport_%s.txt"
        % (skuev, datetime.now().strftime("%Y%m%d_%H%M")))
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report + "\n")
    print("\nReport uložený do: %s" % report_path)

    upload_to_cloud(skuev, gpkg, backup, sum(len(v) for v in errors.values()))


if __name__ == "__main__":
    main()
