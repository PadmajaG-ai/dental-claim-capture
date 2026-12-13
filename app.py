"""Dental Claim Capture - Streamlit front end (Step 1: intake, OCR and records).

Use synthetic or de-identified data only until a compliant host and
access controls are in place.
"""
import hashlib
import json

import pandas as pd
import streamlit as st

import pipeline
import storage

st.set_page_config(page_title="Dental Claim Capture", layout="wide")

SEX_OPTIONS = ["", "Male", "Female", "Other", "Prefer not to say"]
REQUIRED = {
    "name": "Full name",
    "dob": "Date of birth",
    "member_id": "Member ID",
    "insurer": "Insurance payer",
    "dos": "Date of service",
}


def passcode_gate():
    """A shared passcode from Streamlit secrets. If none is set, the app is open."""
    try:
        required = st.secrets.get("APP_PASSWORD")
    except Exception:
        required = None
    if not required:
        st.sidebar.warning("No APP_PASSWORD is set, so anyone with the link can use this app.")
        return True
    if st.session_state.get("authed"):
        return True
    st.title("Dental Claim Capture")
    pw = st.text_input("Passcode", type="password")
    if st.button("Enter"):
        if pw == required:
            st.session_state["authed"] = True
            st.rerun()
        st.error("Wrong passcode.")
    return False


def merge_headers(results):
    merged = {}
    for r in results:
        for k, v in r["header"].items():
            if v and not merged.get(k):
                merged[k] = v
    return merged


def merge_lines(results):
    seen, out = set(), []
    for r in results:
        for it in r["line_items"]:
            key = (it["code"], it["date"], it["fee"], it["tooth"])
            if key not in seen:
                seen.add(key)
                out.append(it)
    return out


def signature(results):
    return hashlib.sha256("".join(r["sha256"] for r in results).encode()).hexdigest()[:10]


if not passcode_gate():
    st.stop()

st.title("Dental Claim Capture")
st.caption("Step 1: upload documents, check the extracted values, save the record. "
           "Use synthetic or de-identified data only.")


tab_new, tab_saved, tab_audit = st.tabs(["New intake", "Saved intakes", "Audit log"])

# ---------- New intake ----------
with tab_new:
    reviewer = st.text_input("Your name (written to the audit log) *", key="reviewer").strip()
    synthetic_ok = st.checkbox("These files contain only synthetic or de-identified data",
                               key="synthetic_ok")

    st.subheader("1. Upload documents (optional)")
    files = st.file_uploader("Bills, reports or prescriptions (PDF, PNG, JPG)",
                             type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=True)
    if st.button("Read documents", disabled=not (files and synthetic_ok)):
        with st.spinner("Reading documents. Scanned pages can take a while..."):
            st.session_state["results"] = [pipeline.process(f.name, f.getvalue()) for f in files]
    if not (files and synthetic_ok):
        st.caption("To read a document, upload it and tick the synthetic-data box. "
                   "You can also type the details in below without any upload.")

    results = st.session_state.get("results") or []
    if results:
        st.subheader("What was read")
        st.dataframe(pd.DataFrame([{
            "file": r["source"], "route": r["route"], "pages": r["pages"],
            "fields found": len(r["header"]), "procedure lines": len(r["line_items"]),
            "fingerprint": r["sha256"][:12],
        } for r in results]), hide_index=True)
        for r in results:
            for w in r["warnings"]:
                st.warning(f"{r['source']}: {w}")

    header = merge_headers(results)
    sig = signature(results) if results else "manual"

    st.subheader("2. Patient and service details")
    st.caption("Values from the document appear here. Correct them, or type them in by hand.")
    c1, c2, c3 = st.columns(3)
    name = c1.text_input("Full name (Last, First) *", header.get("name", ""), key=f"{sig}_name")
    dob = c2.text_input("Date of birth (YYYY-MM-DD) *", header.get("dob", ""), key=f"{sig}_dob")
    sex_default = header.get("sex", "")
    sex = c3.selectbox("Sex", SEX_OPTIONS,
                       index=SEX_OPTIONS.index(sex_default) if sex_default in SEX_OPTIONS else 0,
                       key=f"{sig}_sex")
    c4, c5, c6 = st.columns(3)
    patient_id = c4.text_input("Patient ID", header.get("patient_id", ""), key=f"{sig}_pid")
    phone = c5.text_input("Phone", header.get("phone", ""), key=f"{sig}_phone")
    address = c6.text_input("Address", header.get("address", ""), key=f"{sig}_addr")
    c7, c8, c9 = st.columns(3)
    insurer = c7.text_input("Insurance payer *", header.get("insurer", ""), key=f"{sig}_ins")
    member_id = c8.text_input("Member ID *", header.get("member_id", ""), key=f"{sig}_mid")
    group = c9.text_input("Group number", header.get("group_number", ""), key=f"{sig}_grp")
    c10, c11 = st.columns(2)
    dentist = c10.text_input("Treating dentist", header.get("dentist", ""), key=f"{sig}_den")
    dos = c11.text_input("Date of service (YYYY-MM-DD) *", header.get("dos", ""), key=f"{sig}_dos")

    st.markdown("**3. Procedure lines** (add rows with +; codes must be valid CDT codes)")
    lines_df = pd.DataFrame(merge_lines(results), columns=[
        "date", "code", "area", "tooth", "surface", "description", "fee"])
    edited = st.data_editor(lines_df, num_rows="dynamic", hide_index=True, key=f"{sig}_lines")

    values = {"name": name, "dob": dob, "member_id": member_id, "insurer": insurer, "dos": dos}
    missing = [label for k, label in REQUIRED.items() if not values[k].strip()]
    bad_codes = [str(c) for c in edited["code"].dropna() if str(c) not in pipeline.CDT]
    if missing:
        st.warning("Missing required fields: " + ", ".join(missing))
    if bad_codes:
        st.warning("Not valid CDT codes: " + ", ".join(sorted(set(bad_codes))))

    st.subheader("4. Save")
    if not reviewer:
        st.info("Enter your name at the top of this page to enable saving.")
    if st.button("Save record", type="primary", disabled=not reviewer):
        if missing or edited.dropna(how="all").empty:
            st.error("Fill the required fields and add at least one procedure line before saving.")
        elif bad_codes:
            st.error("Correct the procedure codes before saving.")
        else:
            lines = []
            for row in edited.dropna(how="all").to_dict("records"):
                clean = {k: (None if pd.isna(v) else v) for k, v in row.items()}
                if clean.get("fee") is not None:
                    clean["fee"] = float(clean["fee"])
                lines.append(clean)
            payload = {
                "patient": {"name": name, "date_of_birth": dob, "sex": sex or None,
                            "patient_id": patient_id or None, "phone": phone or None,
                            "address": address or None},
                "insurance": {"payer": insurer, "member_id": member_id, "group_number": group or None},
                "service": {"treating_dentist": dentist or None, "date_of_service": dos,
                            "cdt_codes": sorted({str(l["code"]) for l in lines if l.get("code")})},
                "line_items": lines,
                "documents": [{"file": r["source"], "route": r["route"], "sha256": r["sha256"],
                               "pages": r["pages"]} for r in results],
                "reviewer": reviewer,
            }
            intake_id = storage.save_intake(payload, actor=reviewer)
            st.success(f"Saved as {intake_id}. It appears under Saved intakes.")

# ---------- Saved intakes ----------
with tab_saved:
    rows = storage.list_intakes()
    if not rows:
        st.info("No saved records yet.")
    else:
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        chosen = st.selectbox("Open a record", [r["id"] for r in rows])
        record = storage.get_intake(chosen)
        if record:
            st.json(record)
            st.download_button("Download JSON", json.dumps(record, indent=2),
                               file_name=f"{chosen}.json", mime="application/json")
            with st.expander("Delete this record"):
                confirm = st.checkbox("I understand this cannot be undone", key=f"del_{chosen}")
                if st.button("Delete record", disabled=not (confirm and reviewer)):
                    storage.delete_intake(chosen, actor=reviewer)
                    st.rerun()
                if not reviewer:
                    st.caption("Enter your name in the sidebar to delete.")

# ---------- Audit log ----------
with tab_audit:
    st.caption("Every save, update and delete, with who made it and when.")
    audit = storage.audit_rows()
    if audit:
        st.dataframe(pd.DataFrame(audit), hide_index=True)
    else:
        st.info("No activity yet.")
