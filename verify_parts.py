
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from apps.main.utils.subdivision_part_generator import generate_subdivision_part_files_logic
from apps.main.utils.survey_region_part_generator import generate_survey_region_part_files_logic
from apps.main.utils.subdivision_generator import get_db_connection
from dotenv import load_dotenv

load_dotenv()

def verify():
    print("--- Verifying Part Modules ---")
    conn = get_db_connection()
    cur = conn.cursor()

    # 1. Fetch a valid village and some survey numbers
    print("Fetching valid district/taluk/village and survey numbers...")
    # Fetch a village that has some survey regions
    cur.execute("""
        SELECT district_code, taluk_code, village_code 
        FROM survey_region 
        LIMIT 1;
    """)
    row = cur.fetchone()
    
    if not row:
        print("❌ No survey data found in database. Cannot verify.")
        return

    dist_code, taluk_code, village_code = row
    dist_code = str(dist_code).strip()
    taluk_code = str(taluk_code).strip()
    village_code = str(village_code).strip()
    
    # Fetch a few survey numbers from this village
    cur.execute("""
        SELECT survey_code 
        FROM survey_region 
        WHERE ltrim(district_code, '0') = %s 
          AND ltrim(taluk_code, '0') = %s 
          AND ltrim(village_code, '0') = %s
        LIMIT 3;
    """, (str(int(dist_code)), str(int(taluk_code)), str(int(village_code))))
    
    surveys = [row[0] for row in cur.fetchall()]
    survey_filter = ", ".join(surveys)
    
    print(f"Testing with: District={dist_code}, Taluk={taluk_code}, Village={village_code}")
    print(f"Survey Filter: {survey_filter}")

    # 2. Test Subdivision Part Generation
    print("\n--- Testing Subdivision Part Generator ---")
    try:
        zip_path = generate_subdivision_part_files_logic(dist_code, taluk_code, village_code, survey_filter)
        print(f"✅ Subdivision Part ZIP generated: {zip_path}")
        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            print("✅ File exists and is valid.")
        else:
            print("❌ File is missing or empty.")
    except Exception as e:
        print(f"❌ Subdivision Part Generation failed: {e}")

    # 3. Test Survey Region Part Generation
    print("\n--- Testing Survey Region Part Generator ---")
    try:
        zip_path = generate_survey_region_part_files_logic(dist_code, taluk_code, village_code, survey_filter)
        print(f"✅ Survey Region Part ZIP generated: {zip_path}")
        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            print("✅ File exists and is valid.")
        else:
            print("❌ File is missing or empty.")
    except Exception as e:
        print(f"❌ Survey Region Part Generation failed: {e}")

    cur.close()
    conn.close()

if __name__ == "__main__":
    verify()
