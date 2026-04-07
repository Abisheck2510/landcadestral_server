import os
from dotenv import load_dotenv

load_dotenv(r'/home/cosaiuser/Abi/landcadestral/.env')

HOSTDB_URL = os.getenv("HOSTDB_URL")


print(HOSTDB_URL)