
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from apps.main.utils.survey_generator import generate_survey_files_logic, get_db_connection

def verify():
    print("--- Verifying Survey Module ---")
    conn = get_db_connection()
    cur = conn.cursor()

    # 1. Fetch a valid village
    print("Fetching valid district/taluk/village...")
    cur.execute("SELECT district_code, taluk_code, village_code FROM village LIMIT 1;")
    row = cur.fetchone()
    
    if not row:
        print("❌ No villages found in database. Cannot verify.")
        return

    dist_code, taluk_code, village_code = row
    # Clean codes (remove whitespace if any, though model/utils handle normalization)
    dist_code = str(dist_code).strip()
    taluk_code = str(taluk_code).strip()
    village_code = str(village_code).strip()
    
    print(f"Testing with: District={dist_code}, Taluk={taluk_code}, Village={village_code}")

    # 2. Test File Generation
    print("Generating files...")
    try:
        zip_path = generate_survey_files_logic(dist_code, taluk_code, village_code)
        print(f"✅ File generated at: {zip_path}")
        
        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            print("✅ Zip file exists and is not empty.")
        else:
            print("❌ Zip file is missing or empty.")

    except Exception as e:
        print(f"❌ Generation failed: {e}")

    cur.close()
    conn.close()

if __name__ == "__main__":
    verify()
