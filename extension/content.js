/**
 * AI Employer Recruitment Assistant - Universal Content Script
 * v4.1 - Enterprise Edition: Background-Delegated Binary Capture
 * * Optimized for:
 * 1. LinkedIn/Naukri Profile Scraping
 * 2. Local PDF Binary Fetching (via Background Service Worker)
 * 3. Manual Text Selection Override
 */

// Global flag to prevent multiple injections in the same tab session
if (typeof window.atsInjected === 'undefined') {
    window.atsInjected = true;
    console.log("✅ RecruitAI Enterprise Script Active (v4.1)");

    /**
     * 1. Unified Message Listener
     * Listens for requests from the Popup or Service Worker
     */
    chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
        // HEARTBEAT CHECK: Simple PING to verify script is alive
        if (request.action === "PING") {
            sendResponse({ success: true, message: "PONG" });
            return;
        }

        // MAIN EXTRACTION ACTION
        if (request.action === "EXTRACT_RESUME") {
            handleHybridExtraction(sendResponse);
            return true; // CRITICAL: Keeps the message channel open for async response
        }
    });
}

/**
 * Orchestrates the extraction based on page type (PDF vs HTML)
 */
async function handleHybridExtraction(sendResponse) {
    try {
        // Detect if current page is a PDF (via URL, Content-Type, or Embed tags)
        const isPdf = window.location.href.toLowerCase().endsWith(".pdf") || 
                      document.contentType === "application/pdf" ||
                      !!document.querySelector('embed[type="application/pdf"]');

        if (isPdf) {
            console.log("📁 PDF Detected: Delegating binary capture to Background Script...");
            
            // For PDFs, we don't scrape the DOM. 
            // We fetch the actual file bytes via the background service worker.
            const base64Data = await fetchPdfViaBackground();
            
            sendResponse({ 
                success: true, 
                isPdf: true, 
                content: base64Data, 
                fileName: resolveCandidateName() + ".pdf",
                method: "background_binary_capture"
            });
        } else {
            console.log("📄 Web Profile Detected: Scraping DOM text...");
            
            // For standard portals like LinkedIn/Naukri
            const data = await performDomExtraction();
            
            // Validation: Ensure we actually got something
            if (!data.content || data.content.length < 50) {
                throw new Error("Extracted content is too short. Please try selecting the text manually.");
            }

            sendResponse({ 
                success: true, 
                isPdf: false, 
                data: data 
            });
        }
    } catch (error) {
        console.error("[RecruitAI] Extraction Failure:", error);
        sendResponse({ success: false, error: error.message });
    }
}

/**
 * Delegates the PDF fetch to background.js
 * This is the ONLY way to bypass the CORS 'null' origin blocks on local files.
 */
async function fetchPdfViaBackground() {
    return new Promise((resolve, reject) => {
        chrome.runtime.sendMessage({
            action: "DOWNLOAD_PDF_BINARY",
            url: window.location.href
        }, (response) => {
            if (chrome.runtime.lastError) {
                reject(new Error("Extension context invalidated. Please refresh the tab."));
            } else if (!response || !response.success) {
                // If this fails, the user likely hasn't enabled "Allow access to file URLs"
                reject(new Error(response?.error || "Background fetch failed. Ensure 'Allow access to file URLs' is enabled."));
            } else {
                resolve(response.data);
            }
        });
    });
}

/**
 * High-quality DOM Extraction for standard web portals
 */
async function performDomExtraction() {
    // Stage A: Check for Manual Selection (User highlighted text)
    const selection = window.getSelection().toString().trim();
    const isHighQualitySelection = selection.length > 50;
    
    // Stage B: Resolve Candidate Name
    const name = resolveCandidateName();

    // Stage C: Identify main content containers
    const profileContainer = document.querySelector(
        '.pv-profile-card-root, #profile-content, .resume-content, .candidate-details, main, [role="main"], #resume-view'
    );

    let content = "";
    let method = "";

    if (isHighQualitySelection) {
        content = selection;
        method = "manual_selection";
    } else if (profileContainer && profileContainer.innerText.length > 200) {
        content = profileContainer.innerText;
        method = "container_detection";
    } else {
        // Broad scrape fallback
        content = getSmartCleanText();
        method = "universal_dom_heuristic";
    }

    return {
        candidate_name: name,
        url: window.location.href,
        content: content.substring(0, 25000), // Standardized length for LLM processing
        method,
        timestamp: new Date().toISOString(),
        site_domain: window.location.hostname
    };
}

/**
 * Comprehensive DOM cleaner for non-standard profile pages
 * Iterates through frames and cleans noise.
 */
function getSmartCleanText() {
    let fullText = document.body.innerText || "";

    // Iterate through all frames in case the profile is in an iframe
    const frames = document.querySelectorAll('iframe');
    frames.forEach(frame => {
        try {
            const frameDoc = frame.contentDocument || frame.contentWindow?.document;
            if (frameDoc && frameDoc.body) {
                fullText += " " + frameDoc.body.innerText;
            }
        } catch (e) {
            // Silently skip cross-origin frames (security restriction)
        }
    });

    // Data cleaning pipeline
    return fullText
        .replace(/<script\b[^>]*>([\s\S]*?)<\/script>/gim, "") // Remove scripts
        .replace(/<style\b[^>]*>([\s\S]*?)<\/style>/gim, "")   // Remove styles
        .replace(/[^\x20-\x7E\n\t]+/g, " ")                   // Remove non-ASCII/Icons
        .replace(/\s+/g, ' ')                                 // Collapse whitespace
        .trim();
}

/**
 * Context-Aware Name Resolver (LinkedIn, Naukri, and Generic)
 */
function resolveCandidateName() {
    // 1. LinkedIn Heading
    const liName = document.querySelector('.text-heading-xlarge, .pv-top-card-section__name, [class*="profile-top-card-bundle--name"]');
    if (liName) return liName.innerText.trim();

    // 2. Standard Page H1
    const h1 = document.querySelector('h1');
    if (h1 && h1.innerText.trim().length > 2) {
        // Remove common suffixes like " | LinkedIn"
        return h1.innerText.trim().split(/ | - | – | : /)[0];
    }

    // 3. Page Title Fallback
    let docTitle = document.title;
    const separators = [' | ', ' - ', ' – ', ' : '];
    for (const sep of separators) {
        if (docTitle.includes(sep)) {
            docTitle = docTitle.split(sep)[0];
        }
    }
    
    // Final clean of title keywords
    return docTitle.replace(/CV|Resume|Profile|LinkedIn|Naukri|PDF/gi, '').trim() || "Candidate";
}