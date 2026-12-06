# Data World 3D

Upload any CSV or Excel file and get an interactive 3D world where every object is a data point.

## Run

    pip install pandas openpyxl streamlit
    python -m streamlit run app.py

Command line, no web app:

    python scripts/auto_spec.py data.csv --out world.html

The generated page loads three.js from a CDN, so viewers need internet.

## Credits

The world engine, domain kits and build script come from the data-world-3d skill by @techwithprateek (MIT). The auto-spec generator and Streamlit app were added on top.
