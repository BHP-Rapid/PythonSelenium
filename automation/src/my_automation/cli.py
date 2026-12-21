"""Interactive command line for the available workflows."""
from my_automation.tasks.fill_template import main as generate_pdfs
from my_automation.tasks.scraper import main as scrape_teams
from my_automation.tasks.fill_staff_template import main as generate_staff_pdfs
from my_automation.tasks.tacoma_staff_scraper import main as scrape_staff
from my_automation.tasks.fill_lorraine_template import main as generate_lorraine_pdfs
from my_automation.tasks.univ_lorraine_members_scraper import main as scrape_lorraine_members
from my_automation.tasks.scrape_profiles import main as generate_profiles
from my_automation.tasks.fill_profile_template import main as fill_profile_template
from my_automation.tasks.fill_profile_marker_template import main as fill_profile_marker_template
# from my_automation.tasks.generate_profiles import main as generate_profiles_rand

def main():
    workflows = {"1": ("Hockey teams", scrape_teams, generate_pdfs), "2": ("Tacoma staff", scrape_staff, generate_staff_pdfs), "3": ("Univ Lorraine", scrape_lorraine_members, generate_lorraine_pdfs), "4": ("Generate profiles", generate_profiles, fill_profile_marker_template)}
    while True:
        print("\nChoose a workflow:")
        for key, (name, _, _) in workflows.items(): print(f"{key}. {name}")
        print("q. Quit")
        choice = input("Selection: ").strip().lower()
        if choice == "q": return
        if choice not in workflows:
            print("Invalid selection. Choose 1, 2, 3, 4, or q."); continue
        name, scrape, generate = workflows[choice]
        print(f"\nRunning {name}...")
        if choice == "4":
            keyword = input("Search keyword (optional; leave blank to scrape all): ").strip()
            scrape(["--keyword", keyword])
        else:
            scrape()
        generate()
        print(f"Finished {name}.")

if __name__ == "__main__": main()
