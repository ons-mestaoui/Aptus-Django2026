// MindAR 1.2.5 still imports sRGBEncoding, removed in three r162. rapport_ar.html maps MindAR's "three" here
// (import-map scope), so it shares the page's three r170 and gets the missing constant.
export * from 'three';
export const sRGBEncoding = 3001;
