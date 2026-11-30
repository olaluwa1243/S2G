import requests
from getpass import getpass

name = input("What's your name? ")
age = int(input("How old are you? "))
city = input("Which city: ").strip()
api_key = getpass("Weather API key: ")

r = requests.get(f"https://api.example.com/weather?q={city}&key={api_key}")
print(f"Hey {name} ({age}), it's {r.json()['temp']} in {city}")

while True:
    cmd = input("> ")
    if cmd == "quit":
        break
    print("you said", cmd)
