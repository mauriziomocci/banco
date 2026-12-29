/** How far the comparison of two texts looks before it gives up and marks all that is between two changes as one.
 *  With 500, the value of the package, it gave up on a file of a thousand lines, and "Restore" took back the changes to keep.
 *  The time is a stop for two texts with little in common: the editor waits for the answer. */
export const PRECISION = { scanLimit: 2000, timeout: 200 };
