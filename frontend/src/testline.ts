/**
 * What is typed after `python` to run one test.
 * The server and the shell divide it into words: in quotes, a folder can have any name.
 */
export const testCommand = (path: string, name: string) => `-m pytest '${`${path}::${name}`.replaceAll("'", "'\\''")}'`;
