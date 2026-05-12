/**
 * AI Employer Recruitment Pro - Popup Controller
 * v4.1 - Enterprise Hybrid Edition (Unified Binary + DOM Scrape)
 */

document.addEventListener('DOMContentLoaded', () => {
    const uploadJdBtn = document.getElementById('upload-jd-btn');
    const analyzeBtn = document.getElementById('analyze-btn');
    const statusDiv = document.getElementById('status-message');
    const resultsDiv = document.getElementById('results-display');
    const btnText = analyzeBtn.querySelector('.btn-text') || analyzeBtn;

    // --- STAGE 0: INITIALIZATION (Restore Session) ---
    chrome.storage.local.get(['activeJdText', 'activeJdName'], (data) => {
        if (data.activeJdText) {
            console.log("Found existing JD session:", data.activeJdName);
            updateStatus(`Active JD: ${data.activeJdName}`, "success");
            analyzeBtn.classList.remove('hidden');
        }
    });

    /**
     * STAGE 1: Handle Master JD PDF Upload
     */
    uploadJdBtn.addEventListener('click', () => {
        const fileInput = document.createElement('input');
        fileInput.type = 'file';
        fileInput.accept = '.pdf';

        fileInput.onchange = async (e) => {
            const file = e.target.files[0];
            if (!file) return;

            updateStatus("📑 Processing Master JD...", "info");
            resultsDiv.classList.add('hidden');
            
            const formData = new FormData();
            formData.append('file', file);

            try {
                const response = await fetch('http://127.0.0.1:8000/upload-jd', {
                    method: 'POST',
                    body: formData
                });

                if (!response.ok) {
                    const errDetail = await response.json();
                    throw new Error(errDetail.detail || "JD Upload failed.");
                }
                
                const result = await response.json();
                
                if (!result.text_content) {
                    throw new Error("Backend did not return extracted JD text.");
                }

                chrome.storage.local.set({ 
                    activeJdId: result.jd_id,
                    activeJdName: file.name,
                    activeJdText: result.text_content 
                }, () => {
                    console.log("✅ Master JD stored locally.");
                    updateStatus(`✅ JD Ready: ${file.name}`, "success");
                    analyzeBtn.classList.remove('hidden');
                    analyzeBtn.disabled = false;
                });

            } catch (err) {
                console.error("Upload Error:", err);
                handleError(err.message.includes('fetch') ? "Server Offline" : err.message);
            }
        };
        fileInput.click();
    });

    /**
     * STAGE 2: Handle Candidate Tab Capture (Hybrid Logic)
     */
    analyzeBtn.addEventListener('click', async () => {
        chrome.storage.local.get(['activeJdText', 'activeJdId'], async (storage) => {
            
            if (!storage.activeJdText) {
                handleError("Please upload a Master JD first.");
                return;
            }

            updateStatus("🔍 Capturing Candidate Data...", "info");
            analyzeBtn.disabled = true;
            resultsDiv.classList.add('hidden');

            try {
                const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });

                const requestExtraction = (tabId) => {
                    chrome.tabs.sendMessage(tabId, { action: "EXTRACT_RESUME" }, async (response) => {
                        
                        if (chrome.runtime.lastError) {
                            console.warn("Script missing. Attempting auto-injection...");
                            injectAndExtract(tabId);
                            return;
                        }

                        if (!response || !response.success) {
                            handleError(response?.error || "Capture failed. Try refreshing the page.");
                            return;
                        }

                        // PREPARE FORM DATA FOR BACKEND
                        const formData = new FormData();
                        formData.append('jd_text', storage.activeJdText);

                        if (response.isPdf) {
                            // CASE A: Binary PDF Capture (via Background Script)
                            console.log("📁 Processing PDF Binary Data...");
                            const blob = base64ToBlob(response.content, 'application/pdf');
                            formData.append('resume_file', blob, response.fileName || "resume.pdf");
                        } else {
                            // CASE B: DOM Scraped Text (LinkedIn/Naukri)
                            console.log("📄 Processing Scraped Web Text...");
                            // Ensure we use the correct response path for DOM text
                            const content = response.data?.content || response.content || "";
                            formData.append('resume_text', content);
                        }

                        await sendToBackend(formData);
                    });
                };

                const injectAndExtract = (tabId) => {
                    chrome.scripting.executeScript({
                        target: { tabId: tabId },
                        files: ["content.js"]
                    }).then(() => {
                        // Delay slightly for script initialization
                        setTimeout(() => requestExtraction(tabId), 250);
                    }).catch(err => {
                        console.error("Injection Error:", err);
                        handleError("Cannot access this tab. Please refresh or check file permissions.");
                    });
                };

                requestExtraction(tab.id);

            } catch (err) {
                console.error("Tab Query Error:", err);
                handleError("Communication failed. Ensure the tab is fully loaded.");
            }
        });
    });

    /**
     * STAGE 3: Unified Backend Communication
     */
    async function sendToBackend(formData) {
        updateStatus("🚀 AI Deep-Scanning Candidate...", "info");

        try {
            const response = await fetch('http://127.0.0.1:8000/analyze', {
                method: 'POST',
                body: formData
            });

            if (!response.ok) {
                const errDetail = await response.json();
                throw new Error(errDetail.detail || "AI Analysis failed.");
            }

            const result = await response.json();
            showSuccess(result);

        } catch (error) {
            console.error("Backend Error:", error);
            handleError(error.message.includes('fetch') ? "Server Offline (127.0.0.1:8000)" : error.message);
        }
    }

    /**
     * Utility: Convert Base64 (from Background Script) to Blob
     */
    function base64ToBlob(base64, type) {
        const binStr = atob(base64);
        const len = binStr.length;
        const arr = new Uint8Array(len);
        for (let i = 0; i < len; i++) {
            arr[i] = binStr.charCodeAt(i);
        }
        return new Blob([arr], { type: type });
    }

    /**
     * Display Results in UI
     */
    function showSuccess(result) {
        updateStatus("✅ Candidate Screened!", "success");
        analyzeBtn.disabled = false;
        if (btnText !== analyzeBtn) btnText.textContent = "Screen Next Candidate";
        
        resultsDiv.classList.remove('hidden');
        const score = result.overall_score || 0;
        const name = result.candidate_name || "Unknown";
        const scoreColor = score >= 75 ? "#059669" : (score >= 45 ? "#d97706" : "#dc2626");

        resultsDiv.innerHTML = `
            <div class="score-container">
                <div class="score-label">Match for ${name}</div>
                <div class="score-value" style="color: ${scoreColor};">${score}%</div>
            </div>
            <div class="results-card">
                <strong>Analysis Details:</strong>
                <div style="color: var(--text-muted); margin-top: 4px; font-size: 12px;">
                    Matched using Enterprise Hybrid Engine. Analysis saved to MongoDB.
                </div>
            </div>
        `;
    }

    /**
     * Update Status Message
     */
    function updateStatus(message, type) {
        statusDiv.textContent = message;
        statusDiv.className = `status-message ${type}`;
        statusDiv.classList.remove('hidden');
        if (type === "info") resultsDiv.classList.add('hidden');
    }

    /**
     * Handle UI Errors
     */
    function handleError(message) {
        updateStatus(`❌ ${message}`, "error");
        analyzeBtn.disabled = false;
        if (btnText !== analyzeBtn) btnText.textContent = "Retry Screening";
    }
});