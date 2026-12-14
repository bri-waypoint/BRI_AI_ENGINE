# app/bri_ai_app.py
# BRI AI Engine - Streamlit Interface
# UPDATED: Fixed inline checkbox + Zillow link table layout
#          One-off search now uses two-step comp selection
#          Bug fix: removed unreachable return in make_google_maps_url

import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import os
import sys
import urllib.parse
from datetime import datetime
import folium
from streamlit_folium import st_folium
import anthropic
from dotenv import load_dotenv

load_dotenv()
CLAUDE_MODEL = os.getenv('CLAUDE_MODEL', 'claude-sonnet-5-5')

current_dir = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.dirname(current_dir)
sys.path.insert(0, root_dir)
sys.path.insert(0, current_dir)

from config.database import (
    get_subject_properties,
    get_database_stats,
    save_one_off_search,
    get_recent_one_off_searches,
    save_property_notes,
    get_property_notes,
    save_analysis_report,
    get_reports_for_property,
    lookup_property_by_address
)

from bri_ai_engine import (
    get_comparable_properties,
    generate_report,
    analyze_property
)

# ============================================================
# PAGE CONFIG
# ============================================================

st.set_page_config(
    page_title="BRI AI Engine",
    page_icon="🏠",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ============================================================
# HELPER FUNCTIONS
# ============================================================

def make_zillow_url(address, city, state):
    try:
        full = f"{address} {city} {state}"
        encoded = urllib.parse.quote(full)
        return f"https://www.zillow.com/homes/{encoded}_rb/"
    except Exception:
        return None

def make_google_maps_url(address, city, state):
    try:
        full = f"{address}, {city}, {state}"
        encoded = urllib.parse.quote(full)
        return f"https://www.google.com/maps/search/?api=1&query={encoded}"
    except Exception:
        return None

def format_price(val):
    try:
        return f"${int(val):,}"
    except Exception:
        return "N/A"

def format_sqft(val):
    try:
        return f"{int(val):,}"
    except Exception:
        return "N/A"

def normalize_home_type(value):
    """Normalize property type values from different
    sources into clean display labels."""
    if not value:
        return None
    mapping = {
        "SINGLE_FAMILY": "Single Family",
        "TOWNHOUSE": "Townhouse",
        "CONDO": "Condo",
        "APARTMENT": "Apartment",
        "Single Family": "Single Family",
        "Townhouse": "Townhouse",
        "Condo": "Condo",
    }
    return mapping.get(value.strip(), value.strip())

def get_street_view_url(address, city, state, width=400, height=250):
    """Build a Google Street View Static API URL for a property."""
    try:
        api_key = (
            os.getenv('GOOGLE_STREET_VIEW_KEY') or
            st.secrets.get('GOOGLE_STREET_VIEW_KEY')
        )
        if not api_key:
            return None
        location = urllib.parse.quote(
            f"{address}, {city}, {state}"
        )
        return (
            f"https://maps.googleapis.com/maps/api/streetview"
            f"?size={width}x{height}"
            f"&location={location}"
            f"&key={api_key}"
            f"&return_error_code=true"
        )
    except Exception:
        return None

def confidence_display(confidence, round_stopped, radius_used):
    """Show confidence badge with search details."""
    colors = {
        'HIGH': '🟢',
        'GOOD': '🔵',
        'MEDIUM': '🟡',
        'LOW': '🔴'
    }
    icon = colors.get(confidence, '⚪')
    messages = {
        'HIGH': f'HIGH confidence — tight subdivision data '
                f'(Round {round_stopped}, {radius_used} mi radius)',
        'GOOD': f'GOOD confidence — immediate area data '
                f'(Round {round_stopped}, {radius_used} mi radius)',
        'MEDIUM': f'MEDIUM confidence — wider neighborhood '
                  f'(Round {round_stopped}, {radius_used} mi radius)',
        'LOW': f'LOW confidence — limited local data, '
               f'wider search required '
               f'(Round {round_stopped}, {radius_used} mi radius)'
    }
    msg = messages.get(confidence, f'Round {round_stopped}')
    return f"{icon} {msg}"

def render_comp_map(subject, comps, selected_comps, map_key):
    """
    Render an interactive folium map showing:
    - Red star marker for the subject property
    - Numbered blue markers for all comp candidates
    - Numbered green markers for selected comps
    Popups show address, price, beds/baths, distance.
    """
    sub_lat = subject.get("latitude")
    sub_lon = subject.get("longitude")
    if not sub_lat or not sub_lon:
        st.warning("Subject property coordinates not available for map.")
        return

    # Filter comps that have coordinates
    mappable = [p for p in comps if p.get("latitude") and p.get("longitude")]
    if not mappable:
        st.info("No coordinate data available for map display.")
        return

    selected_addresses = {p.get("address", "") for p in selected_comps}

    # Build map centered on subject
    m = folium.Map(
        location=[sub_lat, sub_lon],
        zoom_start=13,
        tiles="OpenStreetMap"
    )

    # Subject property - red star
    folium.Marker(
        location=[sub_lat, sub_lon],
        popup=folium.Popup(
            f"<b>SUBJECT</b><br>{subject.get('address', '')}<br>"
            f"{subject.get('bedrooms','')}bd / {subject.get('bathrooms','')}ba<br>"
            f"{int(subject.get('living_area',0)):,} sqft",
            max_width=200
        ),
        tooltip="📍 Subject Property",
        icon=folium.Icon(color="red", icon="home", prefix="fa")
    ).add_to(m)

    # Comp markers - green if selected, blue if not
    for i, p in enumerate(mappable, start=1):
        price = f"${int(p.get('current_price',0)):,}/mo" if p.get("current_price") else "N/A"
        dist = f"{float(p.get('distance_miles',0)):.2f} mi"
        popup_html = (
            f"<b>#{i} {p.get('address','')}</b><br>"
            f"{p.get('city','')}<br>"
            f"{p.get('bedrooms','')}bd / "
            f"{p.get('bathrooms','')}ba | "
            f"{int(p.get('living_area') or 0):,} sqft<br>"
            f"Rent: {price}<br>"
            f"Distance: {dist}"
        )
        # Numbered circle icon matching Zillow style
        div_icon = folium.DivIcon(
            html=f"""
                <div style="
                    background-color: #1a73e8;
                    color: white;
                    border-radius: 50%;
                    width: 28px;
                    height: 28px;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    font-weight: bold;
                    font-size: 12px;
                    border: 2px solid white;
                    box-shadow: 0 2px 4px rgba(0,0,0,0.3);
                    font-family: Arial, sans-serif;
                ">{i}</div>
            """,
            icon_size=(28, 28),
            icon_anchor=(14, 14)
        )
        folium.Marker(
            location=[p["latitude"], p["longitude"]],
            popup=folium.Popup(popup_html, max_width=220),
            tooltip=f"#{i} {p.get('address','')[:40]}",
            icon=div_icon
        ).add_to(m)

    st_folium(m, width=None, height=420, key=map_key, returned_objects=[])


# ============================================================
# BRI CHAT - Pre-search property briefing
# ============================================================

def get_bri_opening_message(subject):
    """
    Generate an intelligent opening message from BRI
    based on the subject property details.
    """
    try:
        api_key = (
            os.getenv('ANTHROPIC_API_KEY') or
            st.secrets.get('ANTHROPIC_API_KEY') or
            st.secrets.get('CLAUDE_API_KEY')
        )
        client = anthropic.Anthropic(api_key=api_key)

        beds = subject.get('bedrooms', '?')
        baths = subject.get('bathrooms', '?')
        sqft = int(subject.get('living_area', 0)) if subject.get('living_area') else 0
        rent = subject.get('current_rent')
        address = subject.get('address', '')
        city = subject.get('city', '')
        notes = subject.get('notes', '')

        rent_str = f"${int(rent):,}/mo" if rent else "rent not set"
        sqft_str = f"{sqft:,} sqft" if sqft else "sqft unknown"
        notes_str = f"\nExisting notes: {notes}" if notes else ""

        prompt = f"""You are BRI, an expert rental market analyst \
assistant for a property management company in Boise, Idaho. \
You are about to help find comparable rental properties.

Property details:
- Address: {address}, {city}
- Bedrooms: {beds} | Bathrooms: {baths}
- Size: {sqft_str}
- Current rent: {rent_str}{notes_str}

Generate a warm, professional opening message (2-3 sentences max) that:
1. Acknowledges the specific property by address
2. Briefly confirms the key details you know
3. Asks ONE smart opening question to understand \
   what makes this property unique or what the \
   appraiser wants to focus on

Be conversational, not robotic. You are a knowledgeable \
colleague, not a form. Do not use bullet points.
Keep it under 60 words."""

        message = client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}]
        )
        text_block = next(
            (b for b in message.content if getattr(b, "type", None) == "text"),
            None
        )
        return text_block.text if text_block else ""

    except Exception as e:
        beds = subject.get('bedrooms', '?')
        baths = subject.get('bathrooms', '?')
        address = subject.get('address', '')
        return (
            f"I'm ready to help analyze {address}. "
            f"This is a {beds}bd/{baths}ba property. "
            f"What should I know about it before I search for comps?"
        )


def render_bri_chat(subject, tab_key):
    """
    Render the BRI pre-search chat window.
    Returns the full conversation as a formatted string
    for use in the analysis prompt.
    """
    chat_key = f"bri_chat_{tab_key}"
    opened_key = f"bri_chat_opened_{tab_key}"
    last_prop_key = f"bri_chat_last_prop_{tab_key}"

    current_address = subject.get('address', '')

    # Auto-open and generate opening message when
    # property changes or chat hasn't started yet
    if (not st.session_state.get(opened_key) or
            st.session_state.get(last_prop_key) != current_address):

        st.session_state[last_prop_key] = current_address
        st.session_state[opened_key] = True

        # Generate opening message from Claude
        with st.spinner("BRI is reviewing the property..."):
            opening = get_bri_opening_message(subject)

        # Initialize chat with opening message
        st.session_state[chat_key] = [
            {"role": "assistant", "content": opening}
        ]

    st.markdown("### 💬 Brief BRI Before You Search")
    st.caption(
        "Tell BRI what makes this property unique. "
        "Your expertise helps Claude find better comps."
    )

    # Display chat history
    chat_history = st.session_state.get(chat_key, [])

    chat_container = st.container()
    with chat_container:
        for msg in chat_history:
            if msg["role"] == "assistant":
                with st.chat_message("assistant", avatar="🏠"):
                    st.markdown(msg["content"])
            else:
                with st.chat_message("user", avatar="👤"):
                    st.markdown(msg["content"])

    # Chat input
    user_input = st.chat_input(
        "Tell BRI about this property...",
        key=f"chat_input_{tab_key}"
    )

    if user_input:
        # Add user message to history
        chat_history.append({
            "role": "user",
            "content": user_input
        })

        # Get Claude response
        try:
            api_key = (
                os.getenv('ANTHROPIC_API_KEY') or
                st.secrets.get('ANTHROPIC_API_KEY') or
                st.secrets.get('CLAUDE_API_KEY')
            )
            client = anthropic.Anthropic(api_key=api_key)

            beds = subject.get('bedrooms', '?')
            baths = subject.get('bathrooms', '?')
            sqft = int(subject.get('living_area', 0)) if subject.get('living_area') else 0
            rent = subject.get('current_rent')
            rent_str = f"${int(rent):,}/mo" if rent else "rent not set"

            system_prompt = f"""You are BRI, an expert rental \
market analyst for a property management company in Boise, Idaho.

You are gathering information about this property before \
searching for comparable rentals:
- Address: {subject.get('address', '')}, {subject.get('city', '')}
- Bedrooms: {beds} | Bathrooms: {baths}
- Size: {sqft:,} sqft
- Current rent: {rent_str}

Your job is to ask smart follow-up questions to understand:
- What makes this property unique
- What tenant profile it attracts
- Any features that affect rent (parking, garage, \
  updates, views, HOA, pet policy, location factors)
- What the appraiser wants to prioritize in comp selection

Keep responses under 60 words. Be conversational and \
collegial. Ask only ONE question at a time. After no more than \
3 exchanges, stop asking questions and wrap up with \
a closing message telling Shannyn you have enough \
context and she should go ahead and click Find Comps.

To track this, count the number of assistant messages \
in the conversation history. If there are already \
3 or more assistant messages (not counting the \
opening message), your response MUST be a closing \
summary of what you learned, not another question."""

            api_messages = [
                {"role": m["role"], "content": m["content"]}
                for m in chat_history
            ]

            response = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                system=system_prompt,
                messages=api_messages
            )

            text_block = next(
                (b for b in response.content if getattr(b, "type", None) == "text"),
                None
            )
            assistant_reply = text_block.text if text_block else ""
            chat_history.append({
                "role": "assistant",
                "content": assistant_reply
            })

        except Exception as e:
            print(f"BRI CHAT ERROR: {type(e).__name__}: {str(e)}")
            chat_history.append({
                "role": "assistant",
                "content": (
                    f"Chat error: {type(e).__name__}: {str(e)[:100]}"
                )
            })

        st.session_state[chat_key] = chat_history
        st.rerun()

    # Return conversation as formatted string
    # for use in the analysis prompt
    if len(chat_history) > 1:
        conversation_text = "\n\nAPPRAISER PRE-SEARCH BRIEFING:\n"
        conversation_text += "=" * 40 + "\n"
        for msg in chat_history:
            role = "BRI" if msg["role"] == "assistant" else "Appraiser"
            conversation_text += f"{role}: {msg['content']}\n\n"
        conversation_text += "=" * 40
        return conversation_text

    return ""


def build_selectable_comp_table(props, table_key,
                                price_label="Rent/Mo", map_key=None):
    """
    Display a sortable selectable comp table.
    Each row uses st.columns so checkbox and Zillow link
    are truly inline with all property data on one row.
    Returns list of selected property dicts.
    """
    if not props:
        return []

    # Sort controls
    sort_col = st.selectbox(
        "Sort by:",
        options=["Miles", "Date", "SqFt", "Beds", price_label],
        key=f"sort_{table_key}"
    ) if len(props) > 1 else "Miles"

    # Sort the props list
    def sort_key(p):
        if sort_col == "Miles":
            return float(p.get("distance_miles") or 99)
        elif sort_col == "Date":
            return str(p.get("last_seen_date") or "")
        elif sort_col == "SqFt":
            return -(float(p.get("living_area") or 0))
        elif sort_col == "Beds":
            return -(float(p.get("bedrooms") or 0))
        else:
            return -(float(p.get("current_price") or 0))

    if sort_col == "Date":
        sorted_props = sorted(
            enumerate(props),
            key=lambda x: str(
                x[1].get("last_seen_date") or ""
            ),
            reverse=True
        )
    else:
        sorted_props = sorted(
            enumerate(props),
            key=lambda x: sort_key(x[1])
        )

    # Column header row
    h = st.columns([0.4, 2.8, 0.7, 0.5, 0.5,
                    0.8, 0.9, 0.9, 0.6])
    headers = ["", "Address", "City", "Bed",
               "Bath", "SqFt", price_label, "Date", "Mi"]
    for col, hdr in zip(h, headers):
        col.markdown(f"**{hdr}**")
    st.markdown(
        "<hr style='margin:2px 0 6px 0;border-color:#ddd;'>",
        unsafe_allow_html=True
    )

    selected = []
    for orig_index, p in sorted_props:
        addr = str(p.get("address", "") or "")
        city = str(p.get("city", "") or "")
        zillow_url = make_zillow_url(addr, city, "ID")
        beds = str(p.get("bedrooms", "") or "")
        baths = str(p.get("bathrooms", "") or "")
        sqft = format_sqft(p.get("living_area"))
        price = format_price(p.get("current_price"))
        date = str(p.get("last_seen_date") or "")[:10]
        miles = f"{float(p.get('distance_miles') or 0):.2f}"

        # Shorten address for display if too long
        addr_display = addr[:35] + "…" if len(addr) > 35 else addr

        row = st.columns([0.4, 2.8, 0.7, 0.5, 0.5,
                          0.8, 0.9, 0.9, 0.6])

        with row[0]:
            checked = st.checkbox(
                "",
                key=f"cb_{table_key}_{orig_index}",
                label_visibility="collapsed"
            )
        with row[1]:
            if zillow_url:
                st.markdown(
                    f'{addr_display} '
                    f'<a href="{zillow_url}" '
                    f'target="_blank">🏠</a>',
                    unsafe_allow_html=True
                )
            else:
                st.markdown(addr_display)
        with row[2]:
            st.markdown(city)
        with row[3]:
            st.markdown(beds)
        with row[4]:
            st.markdown(baths)
        with row[5]:
            st.markdown(sqft)
        with row[6]:
            st.markdown(price)
        with row[7]:
            st.markdown(date)
        with row[8]:
            st.markdown(miles)

        if checked:
            selected.append(p)

    st.caption(
        f"Showing {len(props)} properties — "
        f"click 🏠 to view on Zillow"
    )
    return selected

def build_selectable_comp_cards(props, table_key,
                                price_label="Rent/Mo"):
    if not props:
        return []

    # Sort by miles for map number assignment
    miles_sorted = sorted(
        enumerate(props),
        key=lambda x: float(
            x[1].get("distance_miles") or 99
        )
    )
    map_numbers = {
        orig_index: card_num
        for card_num, (orig_index, _)
        in enumerate(miles_sorted, start=1)
    }

    # Build card HTML for each property
    cards_html = ""
    for orig_index, p in miles_sorted:
        addr = str(p.get("address", "") or "")
        city = str(p.get("city", "") or "")
        beds = p.get("bedrooms", "?")
        baths = p.get("bathrooms", "?")
        sqft = int(p.get("living_area") or 0)
        price = format_price(p.get("current_price"))
        date = str(p.get("last_seen_date") or "")[:10]
        miles = float(p.get("distance_miles") or 0)
        zillow_url = make_zillow_url(addr, city, "ID") or "#"
        map_num = map_numbers.get(orig_index, "?")
        addr_short = addr[:28] + "..." if len(addr) > 28 else addr

        photo_url = get_street_view_url(
            addr, city, "ID", width=300, height=168
        )

        if photo_url:
            photo_html = (
                f'<img src="{photo_url}" '
                f'style="width:100%;height:168px;'
                f'object-fit:cover;display:block;" '
                f'onerror="this.style.display=\'none\';'
                f'this.nextSibling.style.display=\'flex\';">'
                f'<div style="display:none;height:168px;'
                f'background:#f0f0f0;align-items:center;'
                f'justify-content:center;color:#999;'
                f'font-size:13px;">No photo</div>'
            )
        else:
            photo_html = (
                f'<div style="height:168px;'
                f'background:#f0f0f0;display:flex;'
                f'align-items:center;justify-content:center;'
                f'color:#999;font-size:13px;">No photo</div>'
            )

        cards_html += f"""
        <div class="comp-card"
             id="card_{table_key}_{orig_index}"
             onclick="toggleCard('{table_key}_{orig_index}')"
             style="
                min-width:280px;max-width:280px;
                border:2px solid #e0e0e0;
                border-radius:10px;
                overflow:hidden;
                cursor:pointer;
                background:white;
                flex-shrink:0;
                transition:border-color 0.2s,
                box-shadow 0.2s;
             ">
            <div style="position:relative;">
                {photo_html}
                <div style="
                    position:absolute;top:8px;left:8px;
                    background:#1a73e8;color:white;
                    border-radius:50%;width:28px;height:28px;
                    display:flex;align-items:center;
                    justify-content:center;
                    font-weight:bold;font-size:12px;
                    border:2px solid white;
                    box-shadow:0 2px 4px rgba(0,0,0,0.3);
                    font-family:Arial,sans-serif;
                ">#{map_num}</div>
            </div>
            <div style="padding:10px;">
                <div style="font-weight:bold;font-size:13px;
                    margin-bottom:3px;color:#1a1a1a;">
                    {addr_short}
                </div>
                <div style="color:#666;font-size:12px;
                    margin-bottom:4px;">
                    {city} · {miles:.2f} mi away
                </div>
                <div style="font-size:12px;
                    margin-bottom:4px;color:#444;">
                    🛏 {beds} bd · 🚿 {baths} ba ·
                    📐 {sqft:,} sqft
                </div>
                <div style="font-weight:bold;color:#2d7a2d;
                    font-size:14px;margin-bottom:4px;">
                    💰 {price}/{price_label.split('/')[0]}
                </div>
                <div style="color:#888;font-size:11px;
                    margin-bottom:6px;">📅 {date}</div>
                <a href="{zillow_url}" target="_blank"
                   onclick="event.stopPropagation()"
                   style="font-size:11px;color:#1a73e8;
                   text-decoration:none;">
                   🏠 View on Zillow
                </a>
                <div class="selected-badge"
                     id="badge_{table_key}_{orig_index}"
                     style="display:none;margin-top:6px;
                     background:#2d7a2d;color:white;
                     text-align:center;padding:4px;
                     border-radius:4px;font-size:12px;
                     font-weight:bold;">
                    ✓ Selected
                </div>
            </div>
        </div>
        """

    # Selected indices tracking
    selected_key = f"carousel_selected_{table_key}"
    if selected_key not in st.session_state:
        st.session_state[selected_key] = []

    carousel_html = f"""
    <html>
    <head>
    <style>
        body {{ margin:0;padding:0;
            font-family:Arial,sans-serif; }}
        .carousel-wrapper {{
            position:relative;
            width:100%;
        }}
        .carousel-container {{
            display:flex;
            overflow-x:auto;
            gap:12px;
            padding:10px 40px 10px 10px;
            scroll-behavior:smooth;
            -webkit-overflow-scrolling:touch;
            scrollbar-width:thin;
        }}
        .carousel-container::-webkit-scrollbar {{
            height:6px;
        }}
        .carousel-container::-webkit-scrollbar-thumb {{
            background:#ccc;border-radius:3px;
        }}
        .scroll-btn {{
            position:absolute;top:50%;
            transform:translateY(-50%);
            background:white;border:1px solid #ddd;
            border-radius:50%;width:36px;height:36px;
            display:flex;align-items:center;
            justify-content:center;cursor:pointer;
            font-size:18px;z-index:10;
            box-shadow:0 2px 6px rgba(0,0,0,0.15);
        }}
        .scroll-btn:hover {{
            background:#f5f5f5;
        }}
        .scroll-left {{ left:2px; }}
        .scroll-right {{ right:2px; }}
        .comp-card:hover {{
            border-color:#1a73e8 !important;
            box-shadow:0 4px 12px rgba(26,115,232,0.2);
        }}
        .comp-card.selected {{
            border-color:#2d7a2d !important;
            box-shadow:0 4px 12px rgba(45,122,45,0.2);
        }}
    </style>
    </head>
    <body>
    <div class="carousel-wrapper">
        <div class="scroll-btn scroll-left"
             onclick="scrollCarouselLeft()">‹</div>
        <div class="carousel-container"
             id="carousel_{table_key}">
            {cards_html}
        </div>
        <div class="scroll-btn scroll-right"
             onclick="scrollCarouselRight()">›</div>
    </div>
    <div style="padding:6px 10px;color:#888;font-size:12px;">
        {len(props)} properties ·
        <span id="count_{table_key}">0</span> selected ·
        Click cards to select for analysis
    </div>

    <script>
        var selected = {{}};
        var tableKey = "{table_key}";

        function scrollCarouselLeft() {{
            document.getElementById(
                'carousel_' + tableKey
            ).scrollBy({{left: -300, behavior: 'smooth'}});
        }}
        function scrollCarouselRight() {{
            document.getElementById(
                'carousel_' + tableKey
            ).scrollBy({{left: 300, behavior: 'smooth'}});
        }}
        function toggleCard(cardId) {{
            var card = document.getElementById(
                'card_' + cardId
            );
            var badge = document.getElementById(
                'badge_' + cardId
            );
            if (selected[cardId]) {{
                delete selected[cardId];
                card.classList.remove('selected');
                badge.style.display = 'none';
            }} else {{
                selected[cardId] = true;
                card.classList.add('selected');
                badge.style.display = 'block';
            }}
            updateCount();
        }}
        function updateCount() {{
            var count = Object.keys(selected).length;
            document.getElementById(
                'count_' + tableKey
            ).textContent = count;
        }}
    </script>
    </body>
    </html>
    """

    # Render the carousel
    components.html(carousel_html, height=320,
                    scrolling=False)

    # Since we can't get JS selections back to Python,
    # show a simple multiselect below as the
    # official selection mechanism
    st.markdown(
        "**Step 2 — Select comps for analysis:**"
    )
    st.caption(
        "👆 Browse cards above · "
        "✅ Choose matching numbers below"
    )

    options = []
    option_map = {}
    for orig_index, p in miles_sorted:
        map_num = map_numbers.get(orig_index, "?")
        addr = str(p.get("address", "") or "")
        city = str(p.get("city", "") or "")
        price = format_price(p.get("current_price"))
        miles = float(p.get("distance_miles") or 0)
        label = (
            f"#{map_num} · {addr[:30]} · "
            f"{city} · {price} · {miles:.2f}mi"
        )
        options.append(label)
        option_map[label] = p

    selected_labels = st.multiselect(
        "Selected comps:",
        options=options,
        key=f"multiselect_{table_key}",
        label_visibility="collapsed"
    )

    selected_props = [option_map[l] for l in selected_labels]

    if selected_props:
        st.success(
            f"✓ {len(selected_props)} comp(s) selected"
        )

    return selected_props

# ============================================================
# LOAD DATA
# ============================================================

@st.cache_data(ttl=300)
def load_stats():
    return get_database_stats()

@st.cache_data(ttl=300)
def load_subjects():
    return get_subject_properties()

stats = load_stats()
subjects = load_subjects()

# ============================================================
# HEADER
# ============================================================

st.markdown("# BRI AI Rental Analysis Engine")
st.markdown(
    "*Powered by Claude AI — BRI Vault — RentCast Market Data*"
)
st.markdown("---")

col1, col2, col3, col4, col5 = st.columns(5)
with col1:
    st.metric("Vault Properties",
              f"{stats.get('vault_total', 0):,}")
with col2:
    st.metric("Vault Leased",
              f"{stats.get('vault_leased', 0):,}")
with col3:
    st.metric("RentCast Leased",
              f"{stats.get('rentcast_leased', 0):,}")
with col4:
    st.metric("Shannyn Properties", f"{len(subjects):,}")
with col5:
    st.metric("Saved Reports",
              f"{stats.get('reports_total', 0):,}")

st.markdown("---")

# ============================================================
# SIDEBAR
# ============================================================

with st.sidebar:
    st.markdown("## Search Options")
    use_rentcast = st.checkbox("Include RentCast Data", value=True)
    if use_rentcast:
        st.success(
            f"{stats.get('rentcast_leased', 0):,} "
            f"leased comps available"
        )
    else:
        st.warning("RentCast disabled — Vault only")

    st.markdown("---")
    with st.expander("🔍 Look Up a Specific Property"):
        lookup_text = st.text_input(
            "Address",
            placeholder="Enter full address (e.g. 123 Main St, Boise, ID 83702)",
            label_visibility="collapsed",
            key="manual_lookup_text"
        )
        if st.button("Look Up", key="manual_lookup_button"):
            match = lookup_property_by_address(lookup_text)
            if match:
                price = match.get('current_price')
                rent_display = (
                    f"${price:,.0f}" if price is not None else "N/A"
                )
                st.success(
                    f"**{match['address']}, {match['city']}, "
                    f"{match['state']} {match['zipcode']}**\n\n"
                    f"Beds: {match['bedrooms']} | "
                    f"Baths: {match['bathrooms']} | "
                    f"Rent: {rent_display} | "
                    f"Type: {match['home_type']}"
                )
            else:
                st.warning(
                    "This property wasn't found in the current "
                    "Vault. It may appear after the next "
                    "scheduled scrape on Monday or Thursday."
                )

    st.markdown("---")
    st.markdown("### How Search Works")
    st.markdown(
        "BRI uses a four-round appraisal method:\n\n"
        "🟢 **Round 1** — 1 mile, 15 months\n\n"
        "🔵 **Round 2** — 2 miles, 24 months\n\n"
        "🟡 **Round 3** — 3 miles, 24 months\n\n"
        "🔴 **Round 4** — 5 miles, 24 months\n\n"
        "Search stops when 25+ similar comps found."
    )

# ============================================================
# MAIN TABS
# ============================================================

main_tab1, main_tab2 = st.tabs([
    "Shannyn Portfolio",
    "One-Off Property Search"
])

# ============================================================
# SHARED COMP SELECTION + REPORT DISPLAY LOGIC
# Used by both portfolio and one-off search tabs
# ============================================================

def run_comp_selection_and_report(
    subject, property_id, notes,
    use_rentcast, tab_key,
    save_report=True
):
    """
    Shared two-step workflow used by both tabs.
    tab_key keeps session state separate between tabs.
    save_report=True saves to database (portfolio only).
    """
    # BRI Pre-search chat
    chat_context = render_bri_chat(subject, tab_key)

    st.markdown("---")
    # --------------------------------------------------------
    # STEP 1: FIND COMPS
    # --------------------------------------------------------
    st.markdown("### Step 1 — Find Comps")
    st.info(
        f"**{subject.get('address')}, "
        f"{subject.get('city')}** — "
        f"BRI will search using the four-round appraisal "
        f"method, expanding radius until 25+ similar "
        f"properties are found."
    )

    # Property type checkboxes
    st.markdown("**Select Property Type(s) to Search:**")
    type_cols = st.columns(4)
    with type_cols[0]:
        type_sf = st.checkbox(
            "🏠 Single Family",
            value=False,
            key=f"type_sf_{tab_key}"
        )
    with type_cols[1]:
        type_th = st.checkbox(
            "🏘️ Townhouse",
            value=False,
            key=f"type_th_{tab_key}"
        )
    with type_cols[2]:
        type_co = st.checkbox(
            "🏢 Condo",
            value=False,
            key=f"type_co_{tab_key}"
        )
    with type_cols[3]:
        type_ap = st.checkbox(
            "🏗️ Apartment",
            value=False,
            key=f"type_ap_{tab_key}"
        )

    selected_property_types = []
    if type_sf:
        selected_property_types.append("Single Family")
    if type_th:
        selected_property_types.append("Townhouse")
    if type_co:
        selected_property_types.append("Condo")
    if type_ap:
        selected_property_types.append("Apartment")

    if not selected_property_types:
        st.caption(
            "💡 No type selected — all property types "
            "will be included in search"
        )
    else:
        st.caption(
            f"Searching for: "
            f"{', '.join(selected_property_types)}"
        )

    if st.button(
        "🔍 Find Comps",
        type="primary",
        use_container_width=True,
        key=f"find_comps_{tab_key}"
    ):
        with st.spinner(
            "Running appraisal comp search... (15-30 seconds)"
        ):
            try:
                comp_result = get_comparable_properties(
                    subject=subject,
                    use_rentcast=use_rentcast,
                    property_types=selected_property_types
                )
                st.info("DEBUG: Search internals")
                st.write({
                    "subject_passed": subject,
                    "property_types_passed": selected_property_types,
                    "use_rentcast": use_rentcast,
                    "total_leased_returned": len(comp_result.get('leased', [])),
                    "total_active_returned": len(comp_result.get('active', [])),
                    "confidence": comp_result.get('confidence'),
                    "round_stopped": comp_result.get('round_stopped'),
                    "radius_used": comp_result.get('radius_used'),
                    "vault_leased_count": comp_result.get('vault_leased_count'),
                    "rentcast_leased_count": comp_result.get('rentcast_leased_count'),
                })
                st.write("First 5 leased comps returned:")
                st.write(comp_result.get('leased', [])[:5])
                st.session_state[
                    f"comp_result_{tab_key}"
                ] = comp_result
                st.session_state[
                    f"comps_ready_{tab_key}"
                ] = True
                st.session_state[
                    f"report_ready_{tab_key}"
                ] = False
                st.session_state[
                    f"report_result_{tab_key}"
                ] = None
            except Exception as e:
                st.error(f"Comp search failed: {str(e)}")
                st.exception(e)

    # --------------------------------------------------------
    # STEP 2: SELECT COMPS
    # --------------------------------------------------------
    if st.session_state.get(f"comps_ready_{tab_key}"):
        comp_result = st.session_state[
            f"comp_result_{tab_key}"
        ]
        leased_comps = comp_result.get("leased", [])
        active_comps = comp_result.get("active", [])
        confidence = comp_result.get("confidence", "LOW")
        round_stopped = comp_result.get("round_stopped", 4)
        radius_used = comp_result.get("radius_used", 5.0)

        st.markdown("---")

        # Confidence display
        conf_msg = confidence_display(
            confidence, round_stopped, radius_used
        )
        if confidence == 'HIGH':
            st.success(conf_msg)
        elif confidence == 'GOOD':
            st.info(conf_msg)
        elif confidence == 'MEDIUM':
            st.warning(conf_msg)
        else:
            st.error(conf_msg)

        st.markdown("### Step 2 — Select Your Comps")
        st.markdown(
            "Review the comps below and select the ones "
            "you want to use, then click Generate Report. "
            "Click 🏠 to view any property on Zillow."
        )

        comp_tab1, comp_tab2 = st.tabs([
            f"🏠 Leased Comps ({len(leased_comps)} found)",
            f"📋 Active Listings ({len(active_comps)} found)"
        ])

        with comp_tab1:
            if not leased_comps:
                st.error("No leased comps found.")
                selected_leased = []
            else:
                pre_selected_leased = [
                    p for i, p in enumerate(leased_comps)
                    if st.session_state.get(
                        f"cb_leased_{tab_key}_{i}", False)
                ]
                st.markdown("#### 🗺️ Comp Map")
                st.caption("🔴 Subject  |  🔵 Available comp  |  🟢 Selected comp — click any pin for details")
                render_comp_map(
                    subject=subject,
                    comps=leased_comps,
                    selected_comps=pre_selected_leased,
                    map_key=f"folium_leased_{tab_key}"
                )
                selected_leased = build_selectable_comp_cards(
                    leased_comps,
                    table_key=f"leased_{tab_key}",
                    price_label="Leased/Mo"
                )
                if selected_leased:
                    st.success(
                        f"✓ {len(selected_leased)} leased "
                        f"comp(s) selected"
                    )
                else:
                    st.warning("No leased comps selected yet")

        with comp_tab2:
            if not active_comps:
                st.warning(
                    "No active listings found. "
                    "Analysis will rely on leased comps only."
                )
                selected_active = []
            else:
                pre_selected_active = [
                    p for i, p in enumerate(active_comps)
                    if st.session_state.get(
                        f"cb_active_{tab_key}_{i}", False)
                ]
                st.markdown("#### 🗺️ Comp Map")
                st.caption("🔴 Subject  |  🔵 Available comp  |  🟢 Selected comp — click any pin for details")
                render_comp_map(
                    subject=subject,
                    comps=active_comps,
                    selected_comps=pre_selected_active,
                    map_key=f"folium_active_{tab_key}"
                )
                selected_active = build_selectable_comp_cards(
                    active_comps,
                    table_key=f"active_{tab_key}",
                    price_label="Asking/Mo"
                )
                if selected_active:
                    st.success(
                        f"✓ {len(selected_active)} active "
                        f"listing(s) selected"
                    )
                else:
                    st.warning(
                        "No active listings selected yet"
                    )

        st.markdown("---")

        if len(selected_leased) + len(selected_active) == 0:
            st.warning(
                "No comps selected — your report may be "
                "incomplete."
            )

        # --------------------------------------------------------
        # STEP 3: GENERATE REPORT
        # --------------------------------------------------------
        st.markdown("### Step 3 — Generate Market Report")

        if st.button(
            "📊 Generate Market Report",
            type="primary",
            use_container_width=True,
            key=f"generate_report_{tab_key}"
        ):
            subject_with_notes = dict(subject)
            subject_with_notes["notes"] = notes

            with st.spinner(
                "Analyzing with Claude AI... (30-60 seconds)"
            ):
                try:
                    result = generate_report(
                        subject=subject_with_notes,
                        selected_leased=selected_leased,
                        selected_active=selected_active,
                        chat_context=chat_context
                    )
                    result["radius_used"] = radius_used
                    result["confidence"] = confidence
                    result["round_stopped"] = round_stopped
                    st.session_state[
                        f"report_result_{tab_key}"
                    ] = result
                    st.session_state[
                        f"report_ready_{tab_key}"
                    ] = True

                    # Save to database for portfolio only
                    if save_report and property_id:
                        all_selected = (
                            selected_leased + selected_active
                        )
                        report_id = save_analysis_report(
                            property_id=property_id,
                            property_address=subject.get(
                                "address", ""),
                            property_city=subject.get(
                                "city", ""),
                            report_text=result["analysis"],
                            selected_comps=all_selected,
                            vault_leased_count=len(
                                result.get("vault_leased", [])),
                            rentcast_leased_count=len(
                                result.get(
                                    "rentcast_leased", [])),
                            total_leased_count=result.get(
                                "total_leased", 0),
                            total_active_count=result.get(
                                "total_active", 0),
                            radius_used=radius_used,
                            property_notes=notes
                        )
                        if report_id:
                            st.success(
                                f"Report generated and saved! "
                                f"(Report #{report_id})"
                            )
                        else:
                            st.success("Report generated!")
                    else:
                        st.success("Report generated!")

                except Exception as e:
                    st.error(f"Analysis failed: {str(e)}")
                    st.exception(e)

    # --------------------------------------------------------
    # DISPLAY REPORT
    # --------------------------------------------------------
    if st.session_state.get(f"report_ready_{tab_key}"):
        result = st.session_state.get(
            f"report_result_{tab_key}"
        )
        if result:
            st.markdown("---")
            st.markdown("## Market Report")

            col1, col2, col3, col4, col5 = st.columns(5)
            with col1:
                st.metric("Vault Leased",
                          len(result.get("vault_leased", [])))
            with col2:
                st.metric("RentCast Leased",
                          len(result.get(
                              "rentcast_leased", [])))
            with col3:
                st.metric("Total Leased",
                          result.get("total_leased", 0))
            with col4:
                st.metric("Active Used",
                          result.get("total_active", 0))
            with col5:
                st.metric("Confidence",
                          result.get("confidence", "N/A"))

            st.markdown("---")
            st.markdown(result["analysis"])

            addr = subject.get("address", "property")
            export_text = (
                f"BRI RENTAL ANALYSIS REPORT\n"
                f"Generated: "
                f"{datetime.now().strftime('%B %d, %Y %I:%M %p')}\n"
                f"Property: {subject.get('address', '')}, "
                f"{subject.get('city', '')}\n"
                f"Search Radius: "
                f"{result.get('radius_used')} miles\n"
                f"Confidence: {result.get('confidence')}\n"
                f"Notes: {notes}\n\n"
                f"{'='*60}\n\n"
                f"{result['analysis']}\n\n"
                f"{'='*60}\n"
                f"DATA SUMMARY:\n"
                f"Vault Leased: "
                f"{len(result.get('vault_leased', []))}\n"
                f"RentCast Leased: "
                f"{len(result.get('rentcast_leased', []))}\n"
                f"Total Leased Comps: "
                f"{result.get('total_leased', 0)}\n"
                f"Total Active Comps: "
                f"{result.get('total_active', 0)}\n"
            )
            st.download_button(
                label="⬇️ Download Report",
                data=export_text,
                file_name=(
                    f"BRI_{addr.replace(' ', '_')}_"
                    f"{datetime.now().strftime('%Y%m%d')}.txt"
                ),
                mime="text/plain",
                use_container_width=True,
                key=f"dl_report_{tab_key}"
            )

# ============================================================
# TAB 1: SHANNYN PORTFOLIO
# ============================================================

with main_tab1:
    st.markdown("## Select a Managed Property")

    if not subjects:
        st.error("No subject properties found with coordinates.")
    else:
        property_options = {}
        for s in subjects:
            beds = s.get("bedrooms", "?")
            baths = s.get("bathrooms", "?")
            sqft = int(s.get("living_area", 0)) if s.get(
                "living_area") else 0
            label = (f"{s['address']}, {s['city']} | "
                     f"{beds}bd/{baths}ba | {sqft:,} sqft")
            property_options[label] = s

        selected_label = st.selectbox(
            "Choose a property to analyze:",
            options=list(property_options.keys()),
            index=0,
            key="portfolio_selector",
        )
        subject = property_options[selected_label]
        property_id = subject.get("id")

        # Reset workflow when property changes
        if st.session_state.get("last_property_id") != property_id:
            st.session_state["last_property_id"] = property_id
            st.session_state["comps_ready_portfolio"] = False
            st.session_state["comp_result_portfolio"] = None
            st.session_state["report_ready_portfolio"] = False
            st.session_state["report_result_portfolio"] = None
            saved = get_property_notes(property_id)
            st.session_state["loaded_notes"] = saved

        # Property details
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("Bedrooms",
                      subject.get("bedrooms", "N/A"))
        with col2:
            st.metric("Bathrooms",
                      subject.get("bathrooms", "N/A"))
        with col3:
            sqft_val = int(subject.get(
                "living_area", 0)) if subject.get(
                "living_area") else 0
            st.metric("Square Feet", f"{sqft_val:,}")
        with col4:
            cr = subject.get("current_rent")
            st.metric("Current Rent",
                      f"${int(cr):,}/mo" if cr else "Not Set")

        # Links
        sub_zillow = make_zillow_url(
            subject.get("address", ""),
            subject.get("city", ""), "ID"
        )
        sub_maps = make_google_maps_url(
            subject.get("address", ""),
            subject.get("city", ""), "ID"
        )
        lc1, lc2 = st.columns(2)
        with lc1:
            if sub_zillow:
                st.markdown(f"[View on Zillow]({sub_zillow})")
        with lc2:
            if sub_maps:
                st.markdown(
                    f"[View on Google Maps]({sub_maps})"
                )

        # Notes
        notes = st.text_area(
            "Property Notes (saved per property)",
            value=st.session_state.get("loaded_notes", ""),
            placeholder="e.g., 2-car garage, renovated kitchen, "
                        "renewal pricing, new listing...",
            height=70,
            key=f"notes_{property_id}"
        )

        if st.button("💾 Save Notes", key="save_notes_btn"):
            if save_property_notes(property_id, notes):
                st.session_state["loaded_notes"] = notes
                st.success("Notes saved!")
            else:
                st.error("Could not save notes.")

        st.markdown("---")

        # Run shared two-step workflow
        run_comp_selection_and_report(
            subject=subject,
            property_id=property_id,
            notes=notes,
            use_rentcast=use_rentcast,
            tab_key="portfolio",
            save_report=True
        )

        # --------------------------------------------------------
        # PREVIOUS REPORTS
        # --------------------------------------------------------
        if property_id:
            st.markdown("---")
            with st.expander(
                "📁 Previous Reports for This Property",
                expanded=False
            ):
                prev_reports = get_reports_for_property(
                    property_id, limit=10
                )
                if not prev_reports:
                    st.info(
                        "No previous reports saved for "
                        "this property yet."
                    )
                else:
                    st.markdown(
                        f"**{len(prev_reports)} "
                        f"saved report(s) found**"
                    )
                    report_options = {
                        f"Report from {r['created_at']} — "
                        f"{r['total_leased_count']} "
                        f"leased comps": r
                        for r in prev_reports
                    }
                    selected_report_label = st.selectbox(
                        "Select a previous report to view:",
                        options=list(report_options.keys()),
                        key="prev_report_selector"
                    )
                    if selected_report_label:
                        prev = report_options[
                            selected_report_label
                        ]
                        st.markdown("---")
                        col1, col2, col3 = st.columns(3)
                        with col1:
                            st.metric(
                                "Leased Comps Used",
                                prev.get(
                                    "total_leased_count", 0)
                            )
                        with col2:
                            st.metric(
                                "Active Comps Used",
                                prev.get(
                                    "total_active_count", 0)
                            )
                        with col3:
                            st.metric(
                                "Radius Used",
                                f"{prev.get('radius_used', 0)}"
                                f" mi"
                            )
                        if prev.get("property_notes"):
                            st.info(
                                f"Notes at time of report: "
                                f"{prev['property_notes']}"
                            )
                        st.markdown(prev["report_text"])

                        dl_text = (
                            f"BRI RENTAL ANALYSIS REPORT\n"
                            f"Generated: {prev['created_at']}\n"
                            f"Property: "
                            f"{subject['address']}, "
                            f"{subject.get('city', '')}\n\n"
                            f"{'='*60}\n\n"
                            f"{prev['report_text']}\n"
                        )
                        st.download_button(
                            label="⬇️ Download This Report",
                            data=dl_text,
                            file_name=(
                                f"BRI_"
                                f"{subject['address'].replace(' ', '_')}"
                                f"_prev_report.txt"
                            ),
                            mime="text/plain",
                            key="dl_prev_report"
                        )

# ============================================================
# TAB 2: ONE-OFF PROPERTY SEARCH
# ============================================================

with main_tab2:
    st.markdown("## One-Off Property Analysis")
    st.markdown(
        "Enter any property address for a one-time "
        "rental analysis."
    )

    st.markdown("### Step 1: Enter Property Details")

    with st.form("one_off_form", clear_on_submit=False):
        col1, col2 = st.columns(2)
        with col1:
            oo_address = st.text_input(
                "Street Address",
                placeholder="e.g., 1501 N 26th St"
            )
            oo_city = st.text_input("City", value="Boise")
            oo_state = st.text_input("State", value="ID")
            oo_zipcode = st.text_input(
                "ZIP Code", placeholder="e.g., 83702"
            )
            oo_requester = st.text_input(
                "Requester Name",
                placeholder="e.g., John Smith - ABC Realty"
            )
        with col2:
            oo_bedrooms = st.number_input(
                "Bedrooms",
                min_value=0.0, max_value=10.0,
                value=3.0, step=1.0
            )
            oo_bathrooms = st.number_input(
                "Bathrooms",
                min_value=0.0, max_value=10.0,
                value=2.0, step=0.5
            )
            oo_sqft = st.number_input(
                "Square Footage",
                min_value=0, max_value=10000,
                value=1500, step=50
            )
            oo_year_built = st.number_input(
                "Year Built",
                min_value=1900, max_value=2026,
                value=2000, step=1
            )
            oo_property_type = st.selectbox(
                "Property Type",
                options=[
                    "Single Family", "Townhouse", "Condo"
                ],
                index=0
            )

        oo_notes = st.text_area(
            "Additional Notes",
            placeholder="e.g., 2-car garage, updated kitchen, "
                        "renewal pricing, new listing...",
            height=70
        )
        submitted = st.form_submit_button(
            "Geocode Property",
            type="primary",
            use_container_width=True
        )

    if submitted:
        if not oo_address or not oo_city or not oo_state:
            st.error(
                "Please fill in Address, City, and State!"
            )
        elif (oo_bedrooms <= 0 or
              oo_bathrooms <= 0 or
              oo_sqft <= 0):
            st.error(
                "Please enter valid Bedrooms, Bathrooms, "
                "and Square Footage!"
            )
        else:
            with st.spinner("Geocoding address..."):
                saved = save_one_off_search(
                    address=oo_address,
                    city=oo_city,
                    state=oo_state,
                    zipcode=oo_zipcode,
                    bedrooms=oo_bedrooms,
                    bathrooms=oo_bathrooms,
                    living_area=oo_sqft,
                    year_built=int(
                        oo_year_built
                    ) if oo_year_built else None,
                    property_type=oo_property_type,
                    notes=oo_notes,
                    requester_name=oo_requester,
                )
            if (not saved.get("latitude") or
                    not saved.get("longitude")):
                st.error(
                    "Could not geocode this address "
                    "automatically."
                )
                st.warning(
                    "This may be a new subdivision not "
                    "yet in our mapping database. "
                    "You can enter coordinates manually:"
                )
                col1, col2 = st.columns(2)
                with col1:
                    manual_lat = st.number_input(
                        "Latitude",
                        min_value=42.0,
                        max_value=49.0,
                        value=43.6150,
                        format="%.6f",
                        key="manual_lat"
                    )
                with col2:
                    manual_lon = st.number_input(
                        "Longitude",
                        min_value=-117.5,
                        max_value=-111.0,
                        value=-116.2023,
                        format="%.6f",
                        key="manual_lon"
                    )
                st.caption(
                    "💡 To find coordinates: go to "
                    "Google Maps, right-click the "
                    "property location, and click "
                    "the coordinates at the top "
                    "of the menu to copy them."
                )
                if st.button(
                    "Use Manual Coordinates",
                    key="manual_coords_btn"
                ):
                    saved["latitude"] = manual_lat
                    saved["longitude"] = manual_lon
                    st.session_state["oo_subject"] = saved
                    st.session_state["oo_ready"] = True
                    st.session_state[
                        "comps_ready_oneoff"
                    ] = False
                    st.session_state[
                        "comp_result_oneoff"
                    ] = None
                    st.session_state[
                        "report_ready_oneoff"
                    ] = False
                    st.session_state[
                        "report_result_oneoff"
                    ] = None
                    st.success(
                        f"Using manual coordinates: "
                        f"{manual_lat:.4f}, "
                        f"{manual_lon:.4f}"
                    )
                    st.rerun()
            else:
                st.success(
                    f"Property geocoded! Coordinates: "
                    f"{saved['latitude']:.4f}, "
                    f"{saved['longitude']:.4f}"
                )
                # Reset one-off workflow state
                st.session_state["oo_subject"] = saved
                st.session_state["oo_ready"] = True
                st.session_state["comps_ready_oneoff"] = False
                st.session_state["comp_result_oneoff"] = None
                st.session_state["report_ready_oneoff"] = False
                st.session_state["report_result_oneoff"] = None

    if st.session_state.get("oo_ready"):
        subject = st.session_state["oo_subject"]
        oo_notes_val = subject.get("notes", "")

        st.markdown("---")
        st.markdown("### Step 2: Review Property Details")

        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("Bedrooms",
                      subject.get("bedrooms", "N/A"))
        with col2:
            st.metric("Bathrooms",
                      subject.get("bathrooms", "N/A"))
        with col3:
            st.metric(
                "Square Feet",
                f"{int(subject.get('living_area', 0)):,}"
            )
        with col4:
            yr = subject.get("year_built", "Unknown")
            st.metric("Year Built", yr if yr else "Unknown")

        oo_zillow = make_zillow_url(
            subject.get("address", ""),
            subject.get("city", ""), "ID"
        )
        oo_maps = make_google_maps_url(
            subject.get("address", ""),
            subject.get("city", ""), "ID"
        )
        lc1, lc2 = st.columns(2)
        with lc1:
            if oo_zillow:
                st.markdown(f"[View on Zillow]({oo_zillow})")
        with lc2:
            if oo_maps:
                st.markdown(
                    f"[View on Google Maps]({oo_maps})"
                )

        st.markdown("---")

        # Run shared two-step workflow
        # save_report=False for one-off searches
        run_comp_selection_and_report(
            subject=subject,
            property_id=None,
            notes=oo_notes_val,
            use_rentcast=use_rentcast,
            tab_key="oneoff",
            save_report=False
        )

        if st.button(
            "🔄 Start New Search",
            use_container_width=True,
            key="one_off_clear"
        ):
            st.session_state["oo_ready"] = False
            st.session_state["oo_subject"] = None
            st.session_state["comps_ready_oneoff"] = False
            st.session_state["comp_result_oneoff"] = None
            st.session_state["report_ready_oneoff"] = False
            st.session_state["report_result_oneoff"] = None
            st.rerun()

    st.markdown("---")
    st.markdown("### Recent One-Off Searches")
    recent = get_recent_one_off_searches(limit=10)
    if recent:
        recent_df = pd.DataFrame(recent)
        display_cols = {
            "address": "Address",
            "city": "City",
            "bedrooms": "Beds",
            "bathrooms": "Baths",
            "living_area": "SqFt",
            "property_type": "Type",
            "requester_name": "Requester",
            "created_at": "Date"
        }
        avail = {
            k: v for k, v in display_cols.items()
            if k in recent_df.columns
        }
        display_recent = recent_df[list(avail.keys())].copy()
        display_recent.columns = list(avail.values())
        st.dataframe(display_recent, use_container_width=True)

        recent_options = {
            f"{r['address']}, {r['city']} "
            f"({str(r.get('created_at', ''))[:10]})": r
            for r in recent
        }
        selected_recent = st.selectbox(
            "Re-analyze a recent property:",
            options=["-- Select --"] + list(
                recent_options.keys()
            ),
            key="recent_selector"
        )
        if selected_recent != "-- Select --":
            if st.button("Re-Analyze This Property",
                         key="reanalyze_btn"):
                reanalyze = recent_options[selected_recent]
                st.session_state["oo_subject"] = reanalyze
                st.session_state["oo_ready"] = True
                st.session_state["comps_ready_oneoff"] = False
                st.session_state["comp_result_oneoff"] = None
                st.session_state["report_ready_oneoff"] = False
                st.session_state["report_result_oneoff"] = None
                st.rerun()
    else:
        st.info(
            "No one-off searches yet. "
            "Enter a property above to get started!"
        )
