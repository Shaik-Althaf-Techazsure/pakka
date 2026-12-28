#!/usr/bin/env bash
# Every Patram reading the evaluation uses, then the evaluation. Needs a running Patram server (serve_l4.sh) and the public
# pages (prepare_public.py and prepare_gst_public.py). Safe to stop and start again: pages already read are skipped.
#   usage: run_all.sh [--fresh | --trained] [SERVER_URL]
#     --fresh     put the saved replies aside and read every page again
#     --trained   the server runs the Patram we trained (training/): read only the GST bills again, for the "After training" tables
set -uo pipefail
cd "$(dirname "$0")"
ASIDE="runs_before_$(date +%Y%m%d_%H%M%S)"; TRAINED=
if [ "${1:-}" = --fresh ]; then shift; [ -d runs ] && mv runs "$ASIDE"; fi
if [ "${1:-}" = --trained ]; then shift; TRAINED=1; mkdir -p "$ASIDE"; mv runs/*.trained.* "$ASIDE"/ 2>/dev/null; fi
URL=${1:-http://localhost:8000/v1}; mkdir -p runs
read_set() { python3 -u read_bills.py "data/$1" "runs/$1.$2.jsonl" --prompt "prompts/$3.txt" --max-tokens "$4" --url "$URL" || echo "INCOMPLETE $1 $2"; }
if [ "$TRAINED" ]; then
  for s in bills_practice bills_final gst_public; do
    read_set $s trained.fields gst 400
    python3 -u recheck.py "data/$s" "runs/$s.trained.fields.jsonl" "runs/$s.trained.zoom.jsonl" --url "$URL" || echo "INCOMPLETE $s trained zoom"
  done
  python3 evaluate.py; echo ALL DONE; exit
fi
read_set bills_practice fields gst 400;           read_set bills_practice text transcribe 1800
read_set cord_practice fields receipt 400;        read_set cord_practice text transcribe 1800
read_set bills_final fields gst 400;              read_set bills_final text transcribe 1800
read_set gst_public fields gst 400
read_set cord_test fields receipt 400;            read_set cord_test text transcribe 1800
read_set sroie_practice fields receipt 400;       read_set sroie_practice text transcribe 1800
read_set sroie_test fields receipt 400;           read_set sroie_test text transcribe 1800
# Two other ways of finding doubtful values, for comparison: asking again in other words, and asking for its confidence.
read_set bills_final again gst_again 400;         read_set bills_final confidence gst_confidence 1200
read_set bills_photo fields gst 400
look() { python3 -u recheck.py "data/$1" "runs/$1.fields.jsonl" "runs/$1.$2.jsonl" --url "$URL" "${@:3}" || echo "INCOMPLETE $1 $2"; }
turn() { python3 -u turn.py "data/$1" "runs/$1.fields.jsonl" "runs/$1.$2.jsonl" --url "$URL" "${@:3}" || echo "INCOMPLETE $1 $2"; }
# GSTINs that fail their check digit are read again from an enlarged picture.
for s in bills_practice bills_final gst_public; do look $s zoom; done
# Phone photos: pages that Patram was not sure of are read the other ways up too.
turn bills_photo turned; look bills_photo zoom --turned runs/bills_photo.turned.jsonl; look bills_photo not_turned.zoom
# The rule for that was chosen on the practice bills, read every way up; the upright final bills show that it does no harm.
turn bills_practice all_ways --all
for s in bills_final gst_public; do turn $s turn_check; look $s turn_check.zoom --turned "runs/$s.turn_check.jsonl"; done
python3 evaluate.py
echo ALL DONE
