import { reportRecord } from "./land_layers.js";
const DATABASE="horticalc-land-v2";

function openDB() {
  return new Promise((resolve,reject) => {
    const req=globalThis.indexedDB.open(DATABASE,1);
    req.onupgradeneeded=()=>req.result.createObjectStore("reports",{keyPath:"id"});
    req.onsuccess=()=>resolve(req.result);
    req.onerror=()=>reject(req.error);
  });
}
async function transact(mode,action) {
  const db=await openDB();
  try {
    return await new Promise((resolve,reject)=>{
      const tx=db.transaction("reports",mode);
      const req=action(tx.objectStore("reports"));
      tx.oncomplete=()=>resolve(req.result);
      tx.onerror=()=>reject(tx.error);
      tx.onabort=()=>reject(tx.error);
    });
  } finally { db.close(); }
}
export async function listReports() {
  const records=await transact("readonly",s=>s.getAll());
  return records.map(reportRecord).sort((a,b)=>b.saved.localeCompare(a.saved));
}
export function saveReport(raw) { return transact("readwrite",s=>s.put(reportRecord(raw))); }
export function deleteReport(id) { return transact("readwrite",s=>s.delete(id)); }
