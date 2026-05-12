/**
 * RecruitAI Pro - Background Service Worker
 * v4.0 - Enterprise Privileged Fetcher
 * This script handles binary downloads to bypass browser CORS restrictions.
 */

// 1. Listen for messages from Content Scripts
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    
    // Action: Fetch PDF bytes that Content Script cannot access due to CORS
    if (request.action === "DOWNLOAD_PDF_BINARY") {
        console.log("🚀 Background Fetch triggered for:", request.url);

        fetchBinaryAsBase64(request.url)
            .then(base64Data => {
                sendResponse({ 
                    success: true, 
                    data: base64Data 
                });
            })
            .catch(error => {
                console.error("❌ Background Fetch Failed:", error);
                sendResponse({ 
                    success: false, 
                    error: "CORS/File Access Error: Ensure 'Allow access to file URLs' is checked in extension settings." 
                });
            });

        return true; // Keep the message channel open for the async fetch
    }
});

/**
 * Privileged Fetcher
 * Downloads a URL as a blob and converts to Base64
 */
async function fetchBinaryAsBase64(url) {
    try {
        const response = await fetch(url);
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        
        const blob = await response.blob();
        
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onloadend = () => {
                // reader.result is a data: URL, we only need the Base64 part
                const base64String = reader.result.split(',')[1];
                resolve(base64String);
            };
            reader.onerror = () => {
                reject(new Error("FileReader failed to process blob."));
            };
            reader.readAsDataURL(blob);
        });
    } catch (err) {
        throw err;
    }
}

// 2. Handle Extension Icon Click (Optional: Open Sidebar/Popup)
chrome.action.onClicked.addListener((tab) => {
    console.log("Extension icon clicked on tab:", tab.id);
});

// 3. Keep-alive for Service Worker
console.log("✅ RecruitAI Background Service Worker initialized.");