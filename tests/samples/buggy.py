import os
import json
import winreg
import pandas as pd
import cv2

DATA_FILE = "C:\\Users\\John\\Desktop\\sales.csv"

count = input("How many rows to show? ")
for i in range(count):
    print(i)

df = pd.read_csv(DATA_FILE)
print(totl)

if count is 5:
    print("five")

match count:
    case "1":
        print("one")
