# -*- coding: utf-8 -*-
"""
edit_clip.py – vyrezanie polygónu vrstvy tblHabHlavna zo všetkých polygónov,
ktoré sa s ním prekrývajú (MapovaniePrePS.gpkg).

Použitie:
    python edit_clip.py <cesta_ku_gpkg> <ID>

    <cesta_ku_gpkg>  plná cesta k MapovaniePrePS.gpkg (napr. v priečinku
                     C:\\Users\\RASLAS\\QField\\cloud\\SKUEV####\\)
    <ID>             [RECORDID] polygónu (číslo polygónu na mape), ktorý sa má
                     vyrezať z ostatných polygónov; sám sa mení len o
                     pripojené úlomky (pozri nižšie)

Postup:
  1. nájde polygóny, ktoré sa so zadaným polygónom plošne prekrývajú
     (dotyk hranicou sa nepočíta)
  2. z každého odpočíta geometriu zadaného polygónu a prepočíta [p]
     (plocha v m² z novej geometrie)
  3. úlomky – časti výsledku menšie ako 1 m² – pripojí k susednému väčšiemu
     polygónu, s ktorým majú najdlhšiu spoločnú hranicu (zadaný polygón,
     iný orezaný polygón alebo nezmenený sused); tomu sa tiež prepočíta [p].
     Úlomok bez suseda ostáva v pôvodnom polygóne (upozornenie).
  4. vypíše plán (pôvodná a nová plocha, počet častí, presunuté úlomky) a po
     potvrdení zapíše zmeny (pred zápisom sa vytvorí záloha
     MapovaniePrePS_backup_YYYYMMDD_HHMMSS.gpkg)

Polygón, ktorý leží celý vnútri zadaného polygónu (po vyrezaní by z neho
ostali len úlomky), sa nemení automaticky – skript sa opýta, či ho ponechať
bez zmeny alebo zmazať aj s podriadenými záznamami (tblHabBiotopy +
opatrenia, tblHabDruhy, tblAktivity); pri zmazaní sa jeho prípadné úlomky
pripoja k susedom. Podriadené záznamy ostatných polygónov sa nemenia.

Vyžaduje: osgeo (GDAL) – interpreter s GDAL, napr.
  C:\\Users\\RASLAS\\AppData\\Local\\Programs\\Python\\Python314\\python.exe
"""

import os
import shutil
import sqlite3
import sys
from datetime import datetime

from osgeo import ogr

ogr.UseExceptions()

# slovenské znaky aj v konzole s cp1252
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HLAVNA = "tblHabHlavna"
BIOTOPY = "tblHabBiotopy"
OPATRENIA = "tblHabBiotopyOpatrenia"
DRUHY = "tblHabDruhy"
AKTIVITY = "tblAktivity"

MIN_OVERLAP = 0.01   # m² – menší prekryv sa považuje za dotyk hranicou
SLIVER = 1.0         # m² – menšie časti výsledku sú úlomky, pripoja sa k susedovi
TOUCH_TOL = 0.01     # m – tolerancia pri hľadaní spoločnej hranice úlomku so susedom


# ----------------------------------------------------------------------
# Pomocné funkcie
# ----------------------------------------------------------------------

def ask(prompt, default=None):
    """Vstup z konzoly; Enter vráti predvolenú hodnotu."""
    while True:
        try:
            s = input(prompt).strip()
        except EOFError:
            sys.exit("\nPrerušené – žiadne zmeny neboli zapísané.")
        if s or default is None:
            return s
        return default


def valid(g):
    g = g.Clone()
    return g if g.IsValid() else g.MakeValid()


def polygons_only(g):
    """Z výsledku geometrickej operácie ponechá len plošné časti -> MultiPolygon."""
    if g is None or g.IsEmpty():
        return None
    parts = []
    gtype = ogr.GT_Flatten(g.GetGeometryType())
    if gtype == ogr.wkbPolygon:
        parts.append(g.Clone())
    elif gtype in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        for i in range(g.GetGeometryCount()):
            sub = polygons_only(g.GetGeometryRef(i))
            if sub is not None:
                parts.extend(sub.GetGeometryRef(j).Clone()
                             for j in range(sub.GetGeometryCount()))
    if not parts:
        return None
    out = ogr.Geometry(ogr.wkbMultiPolygon)
    for p in parts:
        if p.GetArea() > 0:
            out.AddGeometry(p)
    return None if out.GetGeometryCount() == 0 else out


def split_slivers(g, limit=SLIVER):
    """Rozdelí MultiPolygon na (ponechané časti ≥ limit alebo None, [úlomky < limit])."""
    if g is None:
        return None, []
    kept = ogr.Geometry(ogr.wkbMultiPolygon)
    slivers = []
    for i in range(g.GetGeometryCount()):
        part = g.GetGeometryRef(i).Clone()
        if part.GetArea() < limit:
            slivers.append(part)
        else:
            kept.AddGeometry(part)
    return (kept if kept.GetGeometryCount() else None), slivers


def shared_border(a, b, tol=TOUCH_TOL):
    """Dĺžka hranice polygónu `b`, ktorá leží (s toleranciou) na úlomku `a`."""
    if a is None or b is None:
        return 0.0
    near = b.Boundary().Intersection(a.Buffer(tol))
    return near.Length() if near is not None and not near.IsEmpty() else 0.0


def best_neighbour(sliver, planned, skip=None, tol=TOUCH_TOL):
    """Kľúč polygónu z `planned` ({kľúč: geometria}), ku ktorému úlomok patrí:
    väčší ako úlomok, s najdlhšou spoločnou hranicou (pri zhode väčší).
    Vráti (kľúč, dĺžka hranice) alebo None."""
    best = None
    area = sliver.GetArea()
    for key, g in planned.items():
        if key == skip or g is None or g.GetArea() <= area:
            continue
        length = shared_border(sliver, g, tol)
        if length <= tol:
            continue
        rank = (length, g.GetArea())
        if best is None or rank > best[0]:
            best = (rank, key)
    return None if best is None else (best[1], best[0][0])


def absorb_slivers(slivers, planned, tol=TOUCH_TOL):
    """Pripojí úlomky k susedným polygónom; mení `planned` na mieste.

    `slivers` je zoznam (kľúč zdrojového polygónu, úlomok), `planned`
    {kľúč: geometria} všetkých polygónov, ku ktorým sa smie pripájať
    (zmazané polygóny v ňom nie sú). Opakuje sa, kým pribúdajú pripojenia –
    úlomok, ktorý sa dotýka len iného úlomku, sa tak pripojí až po ňom.
    Vráti (presuny [(zdroj, cieľ, plocha, spoločná hranica)],
    nepripojené [(zdroj, úlomok)])."""
    moves = []
    pending = list(slivers)
    while pending:
        rest = []
        for src, s in pending:
            hit = best_neighbour(s, planned, tol=tol)
            if hit is None:
                rest.append((src, s))
                continue
            key, length = hit
            planned[key] = polygons_only(valid(planned[key].Union(s)))
            moves.append((src, key, s.GetArea(), length))
        if len(rest) == len(pending):
            break
        pending = rest
    return moves, pending


def run_sql(ds, sql):
    res = ds.ExecuteSQL(sql)
    if res is not None:
        ds.ReleaseResultSet(res)


def refresh_feature_counts(gpkg):
    """GDAL po priamom SQL nastaví počet prvkov v gpkg_ogr_contents na NULL."""
    con = sqlite3.connect(gpkg)
    try:
        for (t,) in con.execute("SELECT table_name FROM gpkg_ogr_contents").fetchall():
            con.execute('UPDATE gpkg_ogr_contents SET feature_count = '
                        '(SELECT COUNT(*) FROM "%s") WHERE table_name = ?' % t, (t,))
        con.commit()
    finally:
        con.close()


def child_counts(ds, recordid):
    """Počty podriadených záznamov polygónu {tabuľka: počet}."""
    counts = {}
    for t in (BIOTOPY, DRUHY, AKTIVITY):
        layer = ds.GetLayerByName(t)
        layer.SetAttributeFilter("fkRECORDID = %d" % recordid)
        counts[t] = layer.GetFeatureCount()
        layer.SetAttributeFilter(None)
    bio = ds.GetLayerByName(BIOTOPY)
    bio.SetAttributeFilter("fkRECORDID = %d" % recordid)
    ids = [f.GetField("id") for f in bio if not f.IsFieldNull("id")]
    bio.SetAttributeFilter(None)
    if ids:
        op = ds.GetLayerByName(OPATRENIA)
        op.SetAttributeFilter("fkHabBiotopyID IN (%s)" % ", ".join(str(i) for i in ids))
        counts[OPATRENIA] = op.GetFeatureCount()
        op.SetAttributeFilter(None)
    else:
        counts[OPATRENIA] = 0
    return counts


# ----------------------------------------------------------------------
# Hlavná logika
# ----------------------------------------------------------------------

def parse_args(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    gpkg, raw = argv[1], argv[2].strip()
    if not os.path.isfile(gpkg):
        sys.exit("Súbor neexistuje: %s" % gpkg)
    if not raw.isdigit():
        sys.exit("Neplatné ID polygónu '%s' – očakávam celé číslo (RECORDID)." % raw)
    return gpkg, int(raw)


def main():
    gpkg, clip_id = parse_args(sys.argv)

    ds = ogr.Open(gpkg, 0)
    if ds is None:
        sys.exit("GPKG sa nedá otvoriť: %s" % gpkg)
    layer = ds.GetLayerByName(HLAVNA)
    if layer is None:
        sys.exit("V GPKG chýba vrstva %s." % HLAVNA)

    layer.SetAttributeFilter("RECORDID = %d" % clip_id)
    clip_feats = [f for f in layer]
    layer.SetAttributeFilter(None)
    if not clip_feats:
        sys.exit("Polygón RECORDID=%s v %s neexistuje." % (clip_id, HLAVNA))
    if len(clip_feats) > 1:
        sys.exit("RECORDID=%s nie je jedinečné (fid %s) – najprv opraviť."
                 % (clip_id, ", ".join(str(f.GetFID()) for f in clip_feats)))
    clip_feat = clip_feats[0]
    if clip_feat.GetGeometryRef() is None:
        sys.exit("Polygón RECORDID=%s nemá geometriu." % clip_id)
    clip_geom = valid(clip_feat.GetGeometryRef())
    clip_area = clip_geom.GetArea()
    print("GPKG: %s" % gpkg)
    print("Vyrezávaný polygón RECORDID=%s (fid=%s), plocha %.0f m²"
          % (clip_id, clip_feat.GetFID(), clip_area))

    # ---- prekrývajúce sa polygóny ----
    layer.SetSpatialFilter(clip_geom)
    affected = []   # (fid, RECORDID, p, old_area, new_geom alebo None, overlap)
    for f in layer:
        if f.GetFID() == clip_feat.GetFID():
            continue
        g = f.GetGeometryRef()
        if g is None:
            continue
        g = valid(g)
        inter = polygons_only(g.Intersection(clip_geom))
        overlap = inter.GetArea() if inter is not None else 0.0
        if overlap <= MIN_OVERLAP:
            continue
        new_geom = polygons_only(g.Difference(clip_geom))
        kept, slivers = split_slivers(new_geom)
        rec = None if f.IsFieldNull("RECORDID") else f.GetField("RECORDID")
        p = None if f.IsFieldNull("p") else f.GetField("p")
        affected.append({
            "fid": f.GetFID(), "rec": rec, "p": p, "old_area": g.GetArea(),
            "geom": g, "overlap": overlap, "kept": kept, "slivers": slivers,
        })
    layer.SetSpatialFilter(None)

    if not affected:
        ds = None
        print("S polygónom RECORDID=%s sa neprekrýva žiadny iný polygón – nie je čo vyrezať."
              % clip_id)
        return

    # ---- polygóny, ktoré by po vyrezaní zanikli ----
    to_delete = []
    for a in affected:
        if a["kept"] is not None:
            continue
        counts = child_counts(ds, a["rec"]) if a["rec"] is not None else {}
        print("\nPolygón RECORDID=%s (fid=%s, %.0f m²) leží celý vnútri polygónu %s – "
              "po vyrezaní by z neho ostali nanajvýš úlomky < %.0f m²."
              % (a["rec"], a["fid"], a["old_area"], clip_id, SLIVER))
        print("  Podriadené záznamy: %s" % ", ".join(
            "%s %d" % (t, n) for t, n in counts.items()) if counts else "  Bez RECORDID.")
        print("    1) ponechať bez zmeny")
        print("    2) zmazať polygón aj s podriadenými záznamami")
        while True:
            s = ask("  Voľba [1]: ", "1")
            if s in ("1", "2"):
                break
            print("  Neplatná voľba.")
        a["skip"] = (s == "1")
        a["children"] = counts
        if s == "2":
            to_delete.append(a)
    to_cut = [a for a in affected if a["kept"] is not None]

    # ---- úlomky -> susedný väčší polygón ----
    # planned = plánovaná geometria všetkých polygónov, ku ktorým sa smie
    # pripájať: zadaný polygón, orezané polygóny (bez úlomkov) a nezmenení
    # susedia úlomkov; zmazané polygóny tam nie sú
    deleted_fids = {a["fid"] for a in to_delete}
    planned = {clip_feat.GetFID(): clip_geom}
    info = {clip_feat.GetFID(): {"rec": clip_id, "old_area": clip_area,
                                 "p": None if clip_feat.IsFieldNull("p")
                                 else clip_feat.GetField("p")}}
    for a in affected:
        info[a["fid"]] = {"rec": a["rec"], "old_area": a["old_area"], "p": a["p"]}
        if a["fid"] not in deleted_fids:
            # ponechaný polygón vnútri zadaného má pôvodnú geometriu
            planned[a["fid"]] = a["kept"] if a["kept"] is not None else a["geom"]
    slivers = [(a["fid"], s) for a in to_cut + to_delete for s in a["slivers"]]
    for _, s in slivers:
        layer.SetSpatialFilter(s.Buffer(TOUCH_TOL))
        for f in layer:
            fid = f.GetFID()
            if fid in planned or fid in deleted_fids or f.GetGeometryRef() is None:
                continue
            planned[fid] = valid(f.GetGeometryRef())
            info[fid] = {"rec": None if f.IsFieldNull("RECORDID") else f.GetField("RECORDID"),
                         "old_area": planned[fid].GetArea(),
                         "p": None if f.IsFieldNull("p") else f.GetField("p")}
        layer.SetSpatialFilter(None)
    moves, orphans = absorb_slivers(slivers, planned)
    for src, s in orphans:
        # úlomok bez suseda ostáva v pôvodnom polygóne (zo zmazaného sa stratí)
        if src not in deleted_fids:
            planned[src] = polygons_only(valid(planned[src].Union(s)))
    z_layer = ogr.GT_HasZ(layer.GetGeomType())
    ds = None

    # zapisujú sa orezané polygóny a všetci, ktorí dostali úlomok
    changed = [a["fid"] for a in to_cut]
    changed += sorted({dst for _, dst, _, _ in moves} - set(changed))

    def rec_of(fid):
        return info[fid]["rec"]

    # ---- plán ----
    print("\n================ PLÁN VYREZANIA ================")
    print("%-9s %-6s %12s %12s %12s %6s %12s" % (
        "RECORDID", "fid", "plocha", "prekryv", "nová plocha", "častí", "staré [p]"))
    warnings = []
    overlap_of = {a["fid"]: a["overlap"] for a in affected}
    for fid in changed:
        g = planned[fid]
        parts = g.GetGeometryCount()
        ov = overlap_of.get(fid)
        print("%-9s %-6s %12.0f %12s %12.0f %6d %12s" % (
            rec_of(fid), fid, info[fid]["old_area"],
            "-" if ov is None else "%.0f" % ov, g.GetArea(), parts,
            "" if info[fid]["p"] is None else info[fid]["p"]))
        if parts > 1:
            warnings.append("RECORDID=%s: výsledok má %d častí." % (rec_of(fid), parts))
    if moves:
        print("\nÚlomky < %.0f m² pripojené k susedovi s najdlhšou spoločnou hranicou:" % SLIVER)
        for src, dst, area, length in moves:
            print("   %.3f m² z RECORDID=%s -> RECORDID=%s (spoločná hranica %.2f m)"
                  % (area, rec_of(src), rec_of(dst), length))
    for src, s in orphans:
        if src in deleted_fids:
            warnings.append("úlomok %.3f m² zo zmazaného RECORDID=%s nemá suseda – "
                            "ostane prázdne miesto." % (s.GetArea(), rec_of(src)))
        else:
            warnings.append("úlomok %.3f m² z RECORDID=%s nemá suseda – ostáva "
                            "v pôvodnom polygóne." % (s.GetArea(), rec_of(src)))
    for a in to_delete:
        print("%-9s %-6s %12.0f %12.0f %12s  zmazať aj s podriadenými záznamami" % (
            a["rec"], a["fid"], a["old_area"], a["overlap"], "-"))
    skipped = [a for a in affected if a.get("skip")]
    if skipped:
        print("Bez zmeny ostanú: RECORDID=%s" % ", ".join(str(a["rec"]) for a in skipped))
    for w in warnings:
        print("UPOZORNENIE: " + w)
    if not to_cut and not to_delete:
        print("Nie je čo zapísať.")
        return

    if ask("\nZapísať zmeny do GPKG? [ano/nie]: ", "nie").lower() not in ("ano", "a", "y", "yes"):
        print("Zrušené – žiadne zmeny neboli zapísané.")
        return

    # ---- zápis ----
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = os.path.splitext(gpkg)[0] + "_backup_" + stamp + ".gpkg"
    shutil.copy2(gpkg, backup)
    print("Záloha vytvorená: %s" % backup)

    ds = ogr.Open(gpkg, 1)
    layer = ds.GetLayerByName(HLAVNA)
    ds.StartTransaction()
    try:
        for fid in changed:
            g = planned[fid].Clone()
            if z_layer:
                g.Set3D(True)
            f = layer.GetFeature(fid)
            f.SetGeometry(g)
            f.SetField("p", int(round(planned[fid].GetArea())))
            layer.SetFeature(f)
        for a in to_delete:
            rec = a["rec"]
            if rec is not None:
                run_sql(ds, "DELETE FROM %s WHERE fkHabBiotopyID IN "
                            "(SELECT id FROM %s WHERE fkRECORDID = %d AND id IS NOT NULL)"
                        % (OPATRENIA, BIOTOPY, rec))
                for t in (BIOTOPY, DRUHY, AKTIVITY):
                    run_sql(ds, "DELETE FROM %s WHERE fkRECORDID = %d" % (t, rec))
                run_sql(ds, "UPDATE %s SET polygon_id_form = NULL WHERE polygon_id_form = %d"
                        % (HLAVNA, rec))
            layer.DeleteFeature(a["fid"])
        ds.CommitTransaction()
    except Exception as e:
        ds.RollbackTransaction()
        ds = None
        sys.exit("CHYBA pri zápise, zmeny vrátené späť: %s" % e)
    ds = None
    refresh_feature_counts(gpkg)

    print("HOTOVO: polygón RECORDID=%s vyrezaný z %d polygónov%s%s."
          % (clip_id, len(to_cut),
             ", zmazaných %d" % len(to_delete) if to_delete else "",
             ", pripojených úlomkov %d" % len(moves) if moves else ""))


if __name__ == "__main__":
    main()
