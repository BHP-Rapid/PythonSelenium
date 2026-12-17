import { useEffect, useMemo, useState } from "react";
import { FontAwesomeIcon } from "@fortawesome/react-fontawesome";
import {
  faAddressBook,
  faArrowUpRightFromSquare,
  faChevronLeft,
  faChevronRight,
  faCircleExclamation,
  faFolderOpen,
  faMagnifyingGlass,
  faRightFromBracket,
  faSort,
  faSortDown,
  faSortUp,
  faXmark,
} from "@fortawesome/free-solid-svg-icons";
import "./DashboardPage.css";
import ThemeToggle from "../../ThemeToggle.jsx";

const PAGE_SIZE = 10;
const COLUMNS = [
  ["First Name", "personal_details.first_name"],
  ["Last Name", "personal_details.last_name"],
  ["Date of Birth", "personal_details.date_of_birth"],
  ["Gender", "personal_details.gender"],
  ["Nationality", "personal_details.nationality"],
  ["Email", "contact_information.email"],
  ["Phone", "contact_information.phone"],
  ["City", "contact_information.city"],
  ["Country", "contact_information.country"],
  ["Job Title", "current_position.job_title"],
  ["Department", "current_position.department"],
  ["Employer", "current_position.employer_organization"],
  ["Start Date", "current_position.start_date"],
  ["Highest Degree", "education.highest_degree"],
  ["Field of Study", "education.field_of_study"],
  ["Skills / Experience", "skills_experience"],
];
const LABELS = {
  first_name: "First name",
  last_name: "Last name",
  date_of_birth: "Date of birth",
  gender: "Gender",
  nationality: "Nationality",
  email: "Email",
  phone: "Phone",
  street_address: "Street address",
  city: "City",
  postal_code: "Postal code",
  country: "Country",
  name: "Name",
  relationship: "Relationship",
  job_title: "Job title",
  department: "Department",
  employer_organization: "Employer / organization",
  work_email: "Work email",
  start_date: "Start date",
  highest_degree: "Highest degree",
  field_of_study: "Field of study",
  institution: "Institution",
  year_completed: "Year completed",
  skills_experience: "Skills / experience",
  notes: "Notes",
  date: "Record date",
};
const RESERVED_FIELDS = new Set(["photo"]);
const TRUNCATED_FIELDS = new Set(["skills_experience", "notes"]);
const valueAt = (record, path) =>
  path.split(".").reduce((value, key) => value?.[key], record) ?? "";
const formatLabel = (field) =>
  LABELS[field] ||
  field
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
const formatValue = (value) => {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.map(formatValue).join(", ");
  if (typeof value === "object")
    return Object.entries(value)
      .map(([key, item]) => `${formatLabel(key)}: ${formatValue(item)}`)
      .join(", ");
  return String(value);
};
const collectAttributePaths = (profiles) => {
  const paths = new Set();
  const visit = (value, prefix = "") => {
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      if (prefix) paths.add(prefix);
      return;
    }
    Object.entries(value).forEach(([key, child]) => {
      if (!prefix && RESERVED_FIELDS.has(key)) return;
      const path = prefix ? `${prefix}.${key}` : key;
      if (child && typeof child === "object" && !Array.isArray(child))
        visit(child, path);
      else paths.add(path);
    });
  };
  profiles.forEach((profile) => visit(profile));
  return [...paths];
};
const labelForPath = (path) => {
  const parts = path.split(".");
  return parts.length > 1
    ? `${formatLabel(parts[parts.length - 1])} (${formatLabel(parts[0])})`
    : formatLabel(path);
};
export default function DashboardPage({ onLogout, theme, onToggleTheme }) {
  const [profiles, setProfiles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState({
    key: "personal_details.last_name",
    direction: "asc",
  });
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(null);

  const columns = useMemo(() => {
    const availablePaths = new Set(collectAttributePaths(profiles));
    const preferredColumns = COLUMNS.filter(([, path]) =>
      availablePaths.has(path),
    );
    const preferredPaths = new Set(preferredColumns.map(([, path]) => path));
    const dynamicColumns = [...availablePaths]
      .filter((path) => !preferredPaths.has(path))
      .sort((a, b) => a.localeCompare(b))
      .map((path) => [labelForPath(path), path]);
    return [...preferredColumns, ...dynamicColumns];
  }, [profiles]);

  useEffect(() => {
    let active = true;
    fetch(`${import.meta.env.BASE_URL}profiles.json`)
      .then((response) => {
        if (!response.ok) throw new Error("Profiles could not be loaded.");
        return response.json();
      })
      .then((data) => {
        if (!Array.isArray(data))
          throw new Error("The profile data has an invalid format.");
        if (active) setProfiles(data);
      })
      .catch((error) => {
        if (active)
          setLoadError(error.message || "Profiles could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const filteredProfiles = useMemo(() => {
    const term = query.trim().toLocaleLowerCase();
    const matching = profiles.filter(
      (profile) =>
        !term ||
        ["personal_details.first_name", "personal_details.last_name"].some(
          (key) =>
            formatValue(valueAt(profile, key))
              .toLocaleLowerCase()
              .includes(term),
        ),
    );
    return matching.sort((a, b) => {
      const result = String(valueAt(a, sort.key)).localeCompare(
        String(valueAt(b, sort.key)),
        undefined,
        { numeric: true, sensitivity: "base" },
      );
      return sort.direction === "asc" ? result : -result;
    });
  }, [profiles, query, sort, columns]);
  const pageCount = Math.max(1, Math.ceil(filteredProfiles.length / PAGE_SIZE));
  const pageProfiles = filteredProfiles.slice(
    (page - 1) * PAGE_SIZE,
    page * PAGE_SIZE,
  );

  function updateQuery(value) {
    setQuery(value);
    setPage(1);
  }
  function toggleSort(key) {
    setSort((current) =>
      current.key === key
        ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "asc" },
    );
  }

  return (
    <div className="dashboard-shell">
      <header className="dashboard-topbar">
        <a className="brand" href="/dashboard">
          <span className="brand-mark">P</span>
          <span>
            People<span className="brand-muted">Ledger</span>
          </span>
        </a>
        <div className="topbar-right">
          <ThemeToggle theme={theme} onToggle={onToggleTheme} />
          <span className="user-chip">
            <span className="user-avatar">A</span>
            <span>Administrator</span>
          </span>
          <button className="logout-button" onClick={onLogout}>
            <FontAwesomeIcon icon={faRightFromBracket} aria-hidden="true" /> Log
            out
          </button>
        </div>
      </header>
      <main className="dashboard-content">
        <div className="dashboard-heading">
          <div>
            <span className="eyebrow">DIRECTORY / PROFILES</span>
            <h1>Profiles</h1>
            <p>A read-only view of your synthetic profile records.</p>
          </div>
          {!loading && !loadError && (
            <div className="stat-card">
              <span className="stat-icon">
                <FontAwesomeIcon icon={faAddressBook} aria-hidden="true" />
              </span>
              <span>
                <strong>{profiles.length}</strong>
                <small>Total profiles</small>
              </span>
            </div>
          )}
        </div>
        <section className="profiles-panel" aria-label="Profile directory">
          <div className="panel-toolbar">
            <div>
              <h2>All profiles</h2>
              <p>
                {loading || loadError
                  ? "Profile directory"
                  : `Showing ${filteredProfiles.length} of ${profiles.length} profiles`}
              </p>
            </div>
            <label className="search-box">
              <FontAwesomeIcon icon={faMagnifyingGlass} aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(event) => updateQuery(event.target.value)}
                placeholder="Search by first or last name"
                aria-label="Search by first or last name"
              />
            </label>
          </div>
          {loading ? (
            <div className="state-message">
              <span className="spinner" />
              Loading profiles...
            </div>
          ) : loadError ? (
            <div className="state-message error-state" role="alert">
              <span className="state-symbol">
                <FontAwesomeIcon
                  icon={faCircleExclamation}
                  aria-hidden="true"
                />
              </span>
              <div>
                <strong>Could not load profiles</strong>
                <p>{loadError}</p>
                <button
                  className="text-button"
                  onClick={() => window.location.reload()}
                >
                  Try again
                </button>
              </div>
            </div>
          ) : profiles.length === 0 ? (
            <div className="state-message">
              <span className="state-symbol">
                <FontAwesomeIcon icon={faFolderOpen} aria-hidden="true" />
              </span>
              <div>
                <strong>No profiles found</strong>
                <p>There are no profile records to display yet.</p>
              </div>
            </div>
          ) : filteredProfiles.length === 0 ? (
            <div className="state-message">
              <span className="state-symbol">
                <FontAwesomeIcon icon={faMagnifyingGlass} aria-hidden="true" />
              </span>
              <div>
                <strong>No matching profiles</strong>
                <p>Try a different first or last name.</p>
              </div>
            </div>
          ) : (
            <>
              <div className="table-scroll" data-region="profile-results">
                <div className="table-frame">
                  <div className="table-frame-inner">
                    <table data-record-type="profile" data-view="directory">
                      <thead>
                        <tr>
                          <th className="row-number-heading">#</th>
                          {columns.map(([label, key]) => (
                            <th
                              key={key}
                              aria-sort={
                                sort.key === key
                                  ? sort.direction === "asc"
                                    ? "ascending"
                                    : "descending"
                                  : "none"
                              }
                            >
                              <button
                                className="sort-button"
                                onClick={() => toggleSort(key)}
                              >
                                {label}
                                <span className="sort-indicator">
                                  {sort.key === key ? (
                                    <FontAwesomeIcon
                                      icon={
                                        sort.direction === "asc"
                                          ? faSortUp
                                          : faSortDown
                                      }
                                    />
                                  ) : (
                                    <FontAwesomeIcon icon={faSort} />
                                  )}
                                </span>
                              </button>
                            </th>
                          ))}
                          <th>
                            <span className="sr-only">Details</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {pageProfiles.map((profile, index) => (
                          <tr
                            key={`${valueAt(profile, "personal_details.first_name")}-${valueAt(profile, "personal_details.last_name")}-${(page - 1) * PAGE_SIZE + index}`}
                            data-record-index={(page - 1) * PAGE_SIZE + index}
                            data-record="profile"
                          >
                            <td className="row-number">
                              {String(
                                (page - 1) * PAGE_SIZE + index + 1,
                              ).padStart(2, "0")}
                            </td>
                            {columns.map(([label, key]) => (
                              <td
                                key={key}
                                data-field={key}
                                className={
                                  key === "contact_information.email"
                                    ? "email-cell"
                                    : ""
                                }
                              >
                                {TRUNCATED_FIELDS.has(key) &&
                                formatValue(valueAt(profile, key)).length > 20
                                  ? `${formatValue(valueAt(profile, key)).slice(0, 20)}...`
                                  : formatValue(valueAt(profile, key))}
                                {key === "personal_details.gender" && (
                                  <span className="sr-only"> ({label})</span>
                                )}
                              </td>
                            ))}
                            <td>
                              <button
                                className="detail-button"
                                onClick={() => setSelected(profile)}
                                aria-label={`View ${valueAt(profile, "personal_details.first_name")} ${valueAt(profile, "personal_details.last_name")} details`}
                              >
                                <FontAwesomeIcon
                                  icon={faArrowUpRightFromSquare}
                                  aria-hidden="true"
                                />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
              <div className="table-footer">
                <span>
                  {filteredProfiles.length
                    ? `Showing ${(page - 1) * PAGE_SIZE + 1}–${Math.min(page * PAGE_SIZE, filteredProfiles.length)} of ${filteredProfiles.length}`
                    : "Showing 0 profiles"}
                </span>
                <div className="pagination">
                  <button
                    onClick={() =>
                      setPage((current) => Math.max(1, current - 1))
                    }
                    disabled={page === 1}
                    aria-label="Previous page"
                  >
                    <FontAwesomeIcon icon={faChevronLeft} aria-hidden="true" />
                  </button>
                  <span>
                    Page <strong>{page}</strong> of <strong>{pageCount}</strong>
                  </span>
                  <button
                    onClick={() =>
                      setPage((current) => Math.min(pageCount, current + 1))
                    }
                    disabled={page === pageCount}
                    aria-label="Next page"
                  >
                    <FontAwesomeIcon icon={faChevronRight} aria-hidden="true" />
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
        <p className="data-caption">
          <span className="data-dot" />
          Synthetic test data <span aria-hidden="true">·</span> Read-only
          directory
        </p>
      </main>
      {selected && (
        <div
          className="modal-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setSelected(null);
          }}
        >
          <section
            className="detail-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="detail-title"
          >
            <div className="modal-header">
              <div>
                <span className="eyebrow">PROFILE DETAILS</span>
                <h2 id="detail-title">
                  {valueAt(selected, "personal_details.first_name")}{" "}
                  {valueAt(selected, "personal_details.last_name")}
                </h2>
                {selected.photo && (
                  <img
                    className="detail-photo"
                    src={`${import.meta.env.BASE_URL}${selected.photo}`}
                    alt={`${valueAt(selected, "personal_details.first_name")} ${valueAt(selected, "personal_details.last_name")}`}
                  />
                )}
              </div>
              <button
                className="modal-close"
                onClick={() => setSelected(null)}
                aria-label="Close details"
              >
                <FontAwesomeIcon icon={faXmark} aria-hidden="true" />
              </button>
            </div>
            {Object.entries(selected)
              .filter(
                ([key, value]) =>
                  !RESERVED_FIELDS.has(key) &&
                  value &&
                  typeof value === "object" &&
                  !Array.isArray(value),
              )
              .map(([key, values]) => (
                <div className="detail-group" key={key}>
                  <h3>{formatLabel(key)}</h3>
                  <dl>
                    {Object.entries(values).map(([field, value]) => (
                      <div key={field}>
                        <dt>{formatLabel(field)}</dt>
                        <dd>{formatValue(value)}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}
            <div className="detail-group">
              <h3>Additional information</h3>
              <dl>
                {Object.entries(selected)
                  .filter(
                    ([key, value]) =>
                      !RESERVED_FIELDS.has(key) &&
                      (!value || typeof value !== "object" || Array.isArray(value)),
                  )
                  .map(([key, value]) => (
                    <div key={key}>
                      <dt>{formatLabel(key)}</dt>
                      <dd>{formatValue(value)}</dd>
                    </div>
                  ))}
              </dl>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
