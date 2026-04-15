#!/bin/bash
# Naukri Auto Profile Update - Daily cron job
# Runs at 10:00 AM IST to update Naukri profile via resume upload

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export NAUKRI_EMAIL="dhyania314@gmail.com"
export NAUKRI_PASSWORD="Abhi@dhyani@sony@214"

cd /Users/abhishekdhyani/Downloads/naukri_automation
source .venv/bin/activate

naukri-auto update-profile >> /Users/abhishekdhyani/Downloads/naukri_automation/data/cron.log 2>&1
