#!/usr/bin/env bash
#SBATCH -A C3SE2026-1-84
#SBATCH -n 16
#SBATCH -t 0-00:05:00

cp ../../data/images_12_test.zip $TMPDIR/ipac_images.zip
#cp ocr_texts.db $TMPDIR/ocr_texts.db

apptainer exec ../ocr_container.sif python ocr_only.py -d $TMPDIR/ocr_texts.db -z $TMPDIR/ipac_images.zip

cp $TMPDIR/ocr_texts.db ocr_texts.db

