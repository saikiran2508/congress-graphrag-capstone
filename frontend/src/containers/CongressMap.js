/**
 * @file React page for the iCitizen Congress map (route /congress).
 * Renders the map markup, starts {@link initCongressMap} on mount, and wires the
 * login pop-up, comment toxicity warnings and rep-death notices to the map.
 * Part of the RIT DSCI 601/602 capstone frontend (Aditi Reddy Doma).
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import AuthPopup from "../components/AuthPopUp";
import ToxicityWarningModal from "../components/ToxicityWarningModal";
import { getS3Image } from "../libs/awsLib";
import { checkCommentToxicity } from "../libs/checkCommentToxicity";
import { REPS_API, TOXICITY_ADMIN_EMAIL } from "./congressMap/constants";
import { renderCongressMapMarkup } from "./congressMap/congressMapMarkup";
import { initCongressMap } from "./congressMap/initCongressMap";
import "./congressMap/congressMapStyles.css";
import "./CongressMap.css";

const DEATH_UPDATE_ADMIN_EMAIL = TOXICITY_ADMIN_EMAIL;
const DEATH_CHECK_CONCURRENCY = 5;

/**
 * Congress map page component.
 * @param {Object} props - App props from the router (signed-in user, auth helpers).
 * @returns {JSX.Element} The map page.
 */
export default function CongressMap(props) {
  const { isAuthenticated, user } = props;
  const [showPopup, setShowPopup] = useState(false);
  const [toxicityWarning, setToxicityWarning] = useState(null);
  const [showDeathModal, setShowDeathModal] = useState(false);
  const [deathReps, setDeathReps] = useState([]);
  const [deathStatus, setDeathStatus] = useState("");
  const [deathLoading, setDeathLoading] = useState(false);
  const [deathAwaitingConfirm, setDeathAwaitingConfirm] = useState(false);
  const [deathRunning, setDeathRunning] = useState(false);
  const [userAvatarUrl, setUserAvatarUrl] = useState(
    () => localStorage.getItem("userAvatarURL") || ""
  );

  const rootRef = useRef(null);
  const engineRef = useRef(null);
  const deathRunRef = useRef(false);
  const deathListRef = useRef(null);
  const optionsRef = useRef({});

  const isDeathAdmin =
    isAuthenticated &&
    (user?.email || "").trim().toLowerCase() === DEATH_UPDATE_ADMIN_EMAIL;

  optionsRef.current = {
    getUser: () => ({
      uid: user?.UID || "",
      name: user?.fullname || user?.username || "Anonymous",
      avatarUrl: userAvatarUrl,
      email: (user?.email || "").trim().toLowerCase(),
    }),
    onLoginRequest: () => setShowPopup(true),
    onVoteRequest: async () => {
      if (!isAuthenticated || !user?.UID) {
        setShowPopup(true);
        return false;
      }
      return true;
    },
    fetchAvatars: async (authorIds) => {
      const avatars = {};
      await Promise.all(
        authorIds.map(async (authorId) => {
          if (!authorId) return;
          try {
            avatars[authorId] = await getS3Image(authorId);
          } catch (e) {
            // Missing avatar falls back to the placeholder in the map UI.
          }
        })
      );
      return avatars;
    },
    onRepCardOpened: () => {
      const root = rootRef.current;
      if (!root) return;
      const repComments = root.querySelector("#rep-comments");
      const repSection = root.querySelector("#rep-section");
      const target = repComments || repSection;
      target?.scrollIntoView({ behavior: "smooth", block: "start" });
    },
    onToxicityBlocked: (payload) => setToxicityWarning(payload),
    onToxicityInspect: (payload) => setToxicityWarning(payload),
  };

  const closeDeathModal = useCallback(() => {
    if (deathRunning) return;
    setShowDeathModal(false);
    setDeathReps([]);
    setDeathStatus("");
    setDeathLoading(false);
    setDeathAwaitingConfirm(false);
  }, [deathRunning]);

  const runDeathUpdates = useCallback(async (reps, uid) => {
    deathRunRef.current = true;
    setDeathRunning(true);
    let updatedCount = 0;
    let deceasedCount = 0;
    let completedCount = 0;
    const total = reps.length;
    let nextIndex = 0;

    const updateProgress = () => {
      setDeathStatus(`Checked ${completedCount} of ${total}`);
    };

    const checkRep = async (rep) => {
      setDeathReps((prev) =>
        prev.map((item) =>
          item.bioguideId === rep.bioguideId ? { ...item, checking: true } : item
        )
      );

      try {
        const res = await fetch(`${REPS_API}/reps/deaths/check`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ uid, bioguideId: rep.bioguideId }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.error || "Failed to check rep death status.");
        }

        if (data.deceased) {
          deceasedCount += 1;
          if (data.updated) updatedCount += 1;
        }

        setDeathReps((prev) =>
          prev.map((item) =>
            item.bioguideId === rep.bioguideId
              ? {
                  ...item,
                  checking: false,
                  deceased: !!data.deceased,
                  deathDate: data.death_date || "",
                  updated: !!data.updated,
                  checked: true,
                }
              : item
          )
        );
      } catch (error) {
        setDeathReps((prev) =>
          prev.map((item) =>
            item.bioguideId === rep.bioguideId
              ? { ...item, checking: false, error: error.message, checked: true }
              : item
          )
        );
      } finally {
        completedCount += 1;
        updateProgress();
      }
    };

    const worker = async () => {
      while (deathRunRef.current) {
        const index = nextIndex;
        nextIndex += 1;
        if (index >= reps.length) break;
        await checkRep(reps[index]);
      }
    };

    updateProgress();
    const workerCount = Math.min(DEATH_CHECK_CONCURRENCY, reps.length);
    await Promise.all(Array.from({ length: workerCount }, () => worker()));

    const cancelled = !deathRunRef.current;
    setDeathRunning(false);
    deathRunRef.current = false;

    if (cancelled && completedCount < total) {
      setDeathStatus(`Stopped after ${completedCount} of ${total}.`);
      return;
    }

    setDeathStatus(
      `Finished. Found ${deceasedCount} deceased${
        updatedCount ? `, updated ${updatedCount} record${updatedCount === 1 ? "" : "s"}` : ""
      }.`
    );
  }, []);

  const startDeathUpdates = useCallback(async () => {
    if (!isDeathAdmin || !user?.UID || deathRunning || deathLoading) return;

    setShowDeathModal(true);
    setDeathReps([]);
    setDeathStatus("Loading representatives...");
    setDeathLoading(true);
    setDeathAwaitingConfirm(false);

    try {
      const res = await fetch(
        `${REPS_API}/reps/deaths/pending?uid=${encodeURIComponent(user.UID)}`
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || "Failed to load representatives.");
      }

      const reps = (data.reps || []).map((rep) => ({
        bioguideId: rep.bioguideId,
        name: rep.name || "Unknown",
        birth: rep.birth || "",
        deceased: false,
        deathDate: "",
        updated: false,
        checking: false,
        checked: false,
        error: "",
      }));

      setDeathReps(reps);
      if (reps.length === 0) {
        setDeathStatus("No representatives with a blank death date were found.");
        return;
      }

      setDeathStatus(
        `Loaded ${reps.length} representative${reps.length === 1 ? "" : "s"} with a blank death date. Review the list, then confirm to start the scan.`
      );
      setDeathAwaitingConfirm(true);
    } catch (error) {
      setDeathStatus(error.message);
    } finally {
      setDeathLoading(false);
    }
  }, [deathLoading, deathRunning, isDeathAdmin, user?.UID]);

  const confirmDeathUpdates = useCallback(async () => {
    if (!user?.UID || !deathAwaitingConfirm || deathRunning || deathReps.length === 0) {
      return;
    }

    setDeathAwaitingConfirm(false);
    await runDeathUpdates(deathReps, user.UID);
  }, [deathAwaitingConfirm, deathReps, deathRunning, runDeathUpdates, user?.UID]);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return undefined;

    renderCongressMapMarkup(root);
    engineRef.current = initCongressMap(root, {
      getUser: () => optionsRef.current.getUser(),
      onLoginRequest: () => optionsRef.current.onLoginRequest(),
      onVoteRequest: (vote) => optionsRef.current.onVoteRequest(vote),
      fetchAvatars: (authorIds) => optionsRef.current.fetchAvatars(authorIds),
      onRepCardOpened: () => optionsRef.current.onRepCardOpened(),
      checkCommentToxicity: (text) => checkCommentToxicity(text),
      onToxicityBlocked: (payload) => optionsRef.current.onToxicityBlocked(payload),
      onToxicityInspect: (payload) => optionsRef.current.onToxicityInspect(payload),
    });

    return () => {
      engineRef.current?.destroy?.();
      engineRef.current = null;
      root.innerHTML = "";
    };
  }, []);

  useEffect(() => {
    document.body.classList.add("congress-route");
    return () => document.body.classList.remove("congress-route");
  }, []);

  useEffect(() => {
    let cancelled = false;

    if (!user?.UID) {
      setUserAvatarUrl("");
      engineRef.current?.refreshAuth?.();
      return undefined;
    }

    (async () => {
      try {
        const url = await getS3Image(user.UID);
        if (!cancelled) setUserAvatarUrl(url);
      } catch (e) {
        if (!cancelled) setUserAvatarUrl("");
      } finally {
        if (!cancelled) engineRef.current?.refreshAuth?.();
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [user?.UID]);

  useEffect(() => {
    engineRef.current?.refreshAuth?.();
  }, [isAuthenticated, user?.UID, user?.email, userAvatarUrl]);

  useEffect(() => {
    return () => {
      deathRunRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!deathRunning || !deathListRef.current) return;
    const active = deathListRef.current.querySelector(".death-update-item.checking");
    active?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [deathStatus, deathRunning]);

  const anyAdminScanRunning = deathRunning || deathLoading;

  return (
    <>
      <div className="congress-map-page">
        <div ref={rootRef} className="congress-map-root" />
        {isDeathAdmin ? (
          <div className="congress-map-admin-actions">
            <button
              type="button"
              className="congress-map-death-update-btn"
              onClick={startDeathUpdates}
              disabled={anyAdminScanRunning}
            >
              Update Deaths
            </button>
          </div>
        ) : null}
      </div>
      {showDeathModal ? (
        <div className="death-update-overlay" onClick={closeDeathModal}>
          <div
            className="death-update-modal"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="death-update-header">
              <h3>Update Deaths</h3>
              <button
                type="button"
                className="death-update-close"
                onClick={closeDeathModal}
                disabled={deathRunning}
              >
                Close
              </button>
            </div>
            {deathStatus ? <p className="death-update-status">{deathStatus}</p> : null}
            <ul className="death-update-list" ref={deathListRef}>
              {deathReps.map((rep) => {
                const classes = ["death-update-item"];
                if (rep.checking) classes.push("checking");
                if (rep.deceased) classes.push("deceased");
                if (rep.error) classes.push("error");

                return (
                  <li key={rep.bioguideId} className={classes.join(" ")}>
                    <span className="death-update-name">{rep.name}</span>
                    <span className="death-update-birth">
                      {rep.birth ? `Born ${rep.birth}` : "Birth date unknown"}
                    </span>
                    {rep.deathDate ? (
                      <span className="death-update-result">Died {rep.deathDate}</span>
                    ) : null}
                    {rep.error ? (
                      <span className="death-update-result">{rep.error}</span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
            {deathAwaitingConfirm && deathReps.length > 0 ? (
              <div className="death-update-actions">
                <button
                  type="button"
                  className="death-update-confirm-btn"
                  onClick={confirmDeathUpdates}
                >
                  Confirm and run scan
                </button>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
      {showPopup ? (
        <AuthPopup onClose={() => setShowPopup(false)} props={props} />
      ) : null}
      <ToxicityWarningModal
        show={Boolean(toxicityWarning)}
        onClose={() => setToxicityWarning(null)}
        toxicity={toxicityWarning?.toxicity}
        labels={toxicityWarning?.labels || []}
        inspectMode={Boolean(toxicityWarning?.inspectMode)}
      />
    </>
  );
}
