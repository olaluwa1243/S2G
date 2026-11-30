# edit these before running!!
INPUT_FILE = "contacts.xlsx"
SHEET_NAME = "Sheet1"
SEND_EMAILS = False
DELAY_SECONDS = 2.5

import openpyxl

wb = openpyxl.load_workbook(INPUT_FILE)
ws = wb[SHEET_NAME]
for row in ws.iter_rows(values_only=True):
    print(row)
