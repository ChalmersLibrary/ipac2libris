#!/usr/bin/env bash
#SBATCH -A C3SE2026-1-84
#SBATCH -n 16
#SBATCH -t 0-01:00:00

apptainer exec ../ocr_container.sif python ocr_all_images.py -d ocr_texts.db -i ipac_images.zip
