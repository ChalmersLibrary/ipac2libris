"""Make sure that you use a python interpreter that has tkinter installed with it"""
# TODO make sure that you can process in several stages
# TODO give the following classifications "correct match"/"not a match"/"needs modification" and a "skip for now" button


import csv
import zipfile
import os
import tkinter as tk
from tkinter import messagebox
from PIL import Image, ImageTk
import io
import traceback # <-- Added traceback for raw error reporting

import webbrowser

# --- Configuration ---
CSV_PATH = "safe_matches_10619180_261105_multiple_best.csv"
ZIP_PATH = "merged_zipfiles.zip"
RESULTS_PATH = "manual_review_results.csv" # <-- Output file name

# Column Headers
IMAGE_ID_HEADER = ""  # Assuming the first column is the image ID
TITLE_HEADER = "Title (Libris)"
AUTHOR_HEADER = "Author (Libris)"
YEAR_HEADER = "Year (Libris)"
LIBRIS_HEADER = "Libris id"

def open_site(this_url):
    webbrowser.open_new(this_url)

class OCRCheckerApp:
    """
    GUI application designed to manually check OCR matches. Contains aggressive debugging 
    to print full Python tracebacks upon failure.
    """
    def __init__(self, master):
        self.master = master
        master.title("OCR Match Confirmation Checker (DEBUG - CHECK TERMINAL)")
        
        self.csv_data = []
        self.current_match_index = 0
        self.current_match_data = None
        self.current_image_id = None
        self.image = None
        self.photo_image = None
        self.review_log = [] # <-- List to store all confirmed/skipped results
        
        self.load_data()
        self.setup_gui()

    def load_data(self):
        """Loads and validates the CSV data, grouping all matches by Image ID."""
        print("\n" + "="*50)
        print("STAGE 1: LOADING AND GROUPING CSV DATA")
        print("="*50)
        
        if not os.path.exists(CSV_PATH):
            messagebox.showerror("File Error", f"CSV file not found at: {CSV_PATH}")
            return False
        if not os.path.exists(ZIP_PATH):
            messagebox.showerror("File Error", f"ZIP file not found at: {ZIP_PATH}")
            return False

        self.grouped_data = {}
        try:
            with open(CSV_PATH, mode='r', newline='', encoding='utf-8') as file:
                reader = csv.DictReader(file)
                
                # Check required headers
                required = [TITLE_HEADER, AUTHOR_HEADER, YEAR_HEADER, LIBRIS_HEADER]
                if not all(h in reader.fieldnames for h in required):
                    raise ValueError(f"Missing required match headers. Found: {reader.fieldnames}")
                
                # We assume the first column (reader.fieldnames[0]) is the Image ID
                self.image_id_header = reader.fieldnames[0]
                
                row_count = 0
                for row in reader:
                    image_id = row.get(self.image_id_header)
                    
                    if not image_id:
                        print(f"[SKIP] Row {row_count+1}: Skipping due to missing Image ID in the first column.")
                        row_count += 1
                        continue
                    
                    match_data = {
                        TITLE_HEADER: row.get(TITLE_HEADER, "N/A"),
                        AUTHOR_HEADER: row.get(AUTHOR_HEADER, "N/A"),
                        YEAR_HEADER: row.get(YEAR_HEADER, "N/A"),
                        LIBRIS_HEADER: row.get(LIBRIS_HEADER, "N/A")
                    }
                    
                    if image_id not in self.grouped_data:
                        self.grouped_data[image_id] = []
                    self.grouped_data[image_id].append(match_data)
                    row_count += 1
            
            print(f"\n[SUCCESS] Loaded and grouped data for {len(self.grouped_data)} unique image groups from {row_count} total rows.")
            return True
        except Exception as e:
            print(f"\n[FATAL] CRITICAL ERROR during CSV loading:")
            traceback.print_exc() # Print full traceback to terminal
            messagebox.showerror("Data Error", "Failed to load CSV. Check terminal for full traceback.")
            return False

    def setup_gui(self):
        """Sets up the Tkinter GUI elements."""
        
        # --- Image Display Area ---
        frame_image = tk.LabelFrame(self.master, text="Index Card Image")
        frame_image.pack(pady=10, padx=10, fill="x")

        self.image_label = tk.Label(frame_image, text="Image will appear here. (Awaiting first match load...)", width=600, height=350, bg='lightgray')
        self.image_label.pack(padx=10, pady=10)

        # --- Match Detail Area ---
        frame_details = tk.LabelFrame(self.master, text="Match Details (Select Best Match)")
        frame_details.pack(pady=10, padx=10, fill="x")
        
        tk.Label(frame_details, text="Title (Libris):", anchor="w").pack(padx=10, pady=2, anchor="w")
        self.lbl_title = tk.Label(frame_details, text="Awaiting selection...", wraplength=600, anchor="w", fg="blue")
        self.lbl_title.pack(padx=10, pady=2, anchor="w")

        tk.Label(frame_details, text="Author (Libris):", anchor="w").pack(padx=10, pady=2, anchor="w")
        self.lbl_author = tk.Label(frame_details, text="Awaiting selection...", wraplength=600, anchor="w", fg="blue")
        self.lbl_author.pack(padx=10, pady=2, anchor="w")
        
        tk.Label(frame_details, text="Year (Libris):", anchor="w").pack(padx=10, pady=2, anchor="w")
        self.lbl_year = tk.Label(frame_details, text="Awaiting selection...", wraplength=600, anchor="w", fg="blue")
        self.lbl_year.pack(padx=10, pady=2, anchor="w")
        
        tk.Label(frame_details, text="Libris id:", anchor="w").pack(padx=10, pady=2, anchor="w")
        self.lbl_libris= tk.Label(frame_details, text="Awaiting selection...", wraplength=600, anchor="w", fg="blue")
        self.lbl_libris.pack(padx=10, pady=2, anchor="w")

        # --- Button Frame ---
        frame_buttons = tk.Frame(self.master)
        frame_buttons.pack(pady=10, padx=10)
        
        tk.Label(frame_buttons, text="Current Image: N/A").pack(pady=5)
        
        self.btn_confirm = tk.Button(frame_buttons, text="1. CONFIRM MATCH", command=lambda: self.process_match_selection("1"))
        self.btn_confirm.pack(side=tk.LEFT, padx=10)
        
        self.btn_modify= tk.Button(frame_buttons, text="2. NEEDS MODICATION", command=lambda: self.process_match_selection("2"))
        self.btn_modify.pack(side=tk.LEFT, padx=10)
        
        self.btn_deny= tk.Button(frame_buttons, text="3. NOT A MATCH", command=lambda: self.process_match_selection("3"))
        self.btn_deny.pack(side=tk.LEFT, padx=10)
        
        self.btn_next_image = tk.Button(frame_buttons, text="4. SKIP FOR NOW ", command=lambda: self.process_next_image("3"))
        self.btn_next_image.pack(side=tk.LEFT, padx=10)
        
        # Initial state set
        self.set_buttons_state(tk.DISABLED)


    def set_buttons_state(self, state):
        """Sets the enabled state for the action buttons."""
        self.btn_confirm.config(state=state)
        self.btn_modify.config(state=state)
        self.btn_deny.config(state=state)
        self.btn_next_image.config(state=state)


    def load_and_display_image(self, image_id):
        """Loads the image from the zip file using PIL."""
        try:
            image_file_name = f"{image_id}.jpeg"
        except:
            return None, "Invalid ID format."
        
        try:
            with zipfile.ZipFile(ZIP_PATH, 'r') as z:
                if image_file_name not in z.namelist():
                    return None, f"Image {image_file_name} not found in ZIP. Check ID or extension."
                
                img_bytes = z.read(image_file_name)
                self.image = Image.open(io.BytesIO(img_bytes))
                
                max_size = (580, 300)
                self.image.thumbnail(max_size)
                
                self.photo_image = ImageTk.PhotoImage(self.image)
                self.image_label.config(image=self.photo_image, text="")
                self.image_label.image = self.photo_image # Keep reference
                return True, None
        except Exception as e:
            # Print full traceback for debugging!
            print(f"\n[CRITICAL DEBUG] Error in load_and_display_image:")
            traceback.print_exc()
            return None, f"CRITICAL ERROR: {e}"


    def display_match(self, match_data):
        """Updates the GUI with the current match's metadata."""
        title = match_data.get(TITLE_HEADER, "N/A")
        author = match_data.get(AUTHOR_HEADER, "N/A")
        year = match_data.get(YEAR_HEADER, "N/A")
        libris = match_data.get(LIBRIS_HEADER, "N/A")

        self.lbl_title.config(text=f"{title}")
        self.lbl_author.config(text=f"{author}")
        self.lbl_year.config(text=f"{year}")
        self.lbl_libris.config(text=f"{libris}")
        self.lbl_libris.bind("<Button-1>", lambda e: open_site(f"{libris}"))
        
        print(f"-> Displayed Match: {title} by {author}")


    def process_match_selection(self, choice):
        """
        Handles the user's action (Confirm/Skip) for the currently displayed match.
        """
        action_map = {
            "1": "CONFIRM",
            "2": "MODIFY",
            "3": "DENY",
            "4": "SKIP",
        }
        action = action_map.get(choice)
        
        if action is None: return
        
        # 1. Log the result
        self.review_log.append({
            'Image ID': self.current_image_id,
            'Confirmation': action,
            'Title': self.current_match_data.get(TITLE_HEADER, "N/A"),
            'Author': self.current_match_data.get(AUTHOR_HEADER, "N/A"),
            'Year': self.current_match_data.get(YEAR_HEADER, "N/A")
        })
        print(f"\n[LOGGED] Action taken: {action} for Image ID: {self.current_image_id}")
        
        # 2. Move to the next match within the current image group
        self.current_match_index += 1
        
        if self.current_match_index >= len(self.grouped_data[self.current_image_id]):
            # All matches for this image are complete. Move to the next unique image.
            self.process_next_image("3")
        else:
            # Display the next match for the current image
            self.current_match_data = self.grouped_data[self.current_image_id][self.current_match_index]
            self.display_match(self.current_match_data)
            self.set_buttons_state(tk.NORMAL)


    def process_next_image(self, choice):
        """
        Handles the transition to the next unique image ID group.
        """
        image_ids = list(self.grouped_data.keys())
        
        # Check if we are on the last image
        if self.current_image_id is None:
            # First run case
            if not image_ids:
                messagebox.showinfo("Complete", "No image data found to process.")
                self.master.quit()
                return
            current_index = 0
        else:
            try:
                current_index = image_ids.index(self.current_image_id)
            except ValueError:
                self.messagebox.showerror("Internal Error", "Failed to find current image ID in the list.")
                return
        
        next_image_id = None
        is_last_image = (current_index == len(image_ids) - 1)

        if choice == "3" and is_last_image:
            messagebox.showinfo("End Session", "You have reached the end of all unique images. Click 'End Check' to save results.")
            self.set_buttons_state(tk.DISABLED)
            return # Stop execution flow here
        
        if choice == "3" and not is_last_image:
            next_image_id = image_ids[current_index + 1]
        else:
            # Should only happen if the user clicks NEXT IMAGE before the end
            return
            
        # Transition logic
        self.current_image_id = next_image_id
        self.current_match_index = 0 # Reset match counter for the new image
        
        # 1. Set Status Text
        status_text = f"Current Image: {self.current_image_id} | Match 1 of {len(self.grouped_data[self.current_image_id])}"
        self.master.winfo_children()[0].config(text=status_text)
        
        # 2. Process the first match for this new image
        self.current_match_data = self.grouped_data[self.current_image_id][self.current_match_index]
        
        # Display the image and match details
        success, err = self.load_and_display_image(self.current_image_id)
        if not success:
            messagebox.showerror("Image Load Error", f"Could not load image: {err}")
            self.image_label.config(image=None, text=f"ERROR: {err}")
        
        self.display_match(self.current_match_data)
        
        self.set_buttons_state(tk.NORMAL)


    def save_results(self):
        """Writes all collected review data to a CSV file."""
        if not self.review_log:
            messagebox.showinfo("Save", "No matches were reviewed. No file saved.")
            return

        try:
            fieldnames = ['Image ID', 'Confirmation', 'Title', 'Author', 'Year', "Libris id"]
            
            with open(RESULTS_PATH, mode='w', newline='', encoding='utf-8') as file:
                writer = csv.DictWriter(file, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(self.review_log)
            
            messagebox.showinfo("SUCCESS", f"Review successfully saved to {RESULTS_PATH}!")
        except Exception as e:
            messagebox.showerror("Save Error", f"Failed to write results to CSV: {e}")


# --- Main Execution ---
if __name__ == "__main__":
    # Check for required external libraries
    try:
        from PIL import Image
    except ImportError:
        print("\n*** CRITICAL ERROR ***")
        print("The Pillow library (PIL) is required for image manipulation.")
        print("Please run: pip install Pillow")
        exit(1)

    root = tk.Tk()
    app = OCRCheckerApp(root)
    
    if app.load_data():
        # Display the first image/match group upon successful load
        app.process_next_image("3")
        
        # Set up the exit hook to ensure saving happens when the window is closed
        def on_closing():
            app.save_results()
            root.destroy()
            
        root.protocol("WM_DELETE_WINDOW", on_closing)
        root.mainloop()
    else:
        pass
