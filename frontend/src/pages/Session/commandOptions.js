export const COMMANDS = {
    mkdir: { description: "Create directories", groups: [{ name: "Directories", options: [
        ["Create Parents", "Create missing parent directories along the path."],
    ] }] },
    rm: { description: "Remove disposable files or folders", groups: [{ name: "Deletion", options: [
        ["Remove Tree", "Remove a folder and its contents recursively."],
    ] }] },
    pwd: { description: "Print the current directory after navigating to it", groups: [{ name: "Navigation", options: [
        ["Current Path", "Move to a target folder, then print its exact path."],
    ] }] },
    cd: { description: "Navigate between folders", groups: [{ name: "Navigation", options: [
        ["Relative Path", "Reach a folder from its parent using a relative path."],
    ] }] },
    touch: { description: "Create files or update their timestamps", groups: [{ name: "Files", options: [
        ["Update Modified Time", "Set a file's modification time without changing its access time."],
    ] }] },
    head: { description: "Read the beginning of a file", groups: [{ name: "Output", options: [
        ["First Lines", "Show a requested number of first lines."],
        ["First Bytes", "Show a requested number of first bytes."],
    ] }] },
    tail: { description: "Read the end of a file", groups: [{ name: "Output", options: [
        ["Last Lines", "Show a requested number of last lines."],
        ["Last Bytes", "Show a requested number of last bytes."],
    ] }] },
    echo: { description: "Print text in the terminal", groups: [{ name: "Output", options: [
        ["Phrase", "Print an exact phrase containing spaces."],
    ] }] },
    ls: { description: "List files and folders", groups: [{ name: "Listing", options: [
        ["Show Hidden", "Include hidden entries."], ["Long Listing", "Show detailed file information."],
    ] }] },
    cat: { description: "Read file contents", groups: [{ name: "Output", options: [
        ["Number Lines", "Add line numbers to the output."], ["Combine Files", "Read more than one file together."],
    ] }] },
    wc: { description: "Count text and file contents", groups: [{ name: "Counts", options: [
        ["Count Lines", "Count lines."], ["Count Words", "Count words."], ["Count Bytes", "Count bytes."], ["Count Characters", "Count characters."],
    ] }] },
    grep: { description: "Search text in files", groups: [
        { name: "Matching", options: [
            ["Case Insensitive", "Ignore letter case."], ["Match By Line", "Match a whole line."], ["Match By Word", "Match a whole word."],
            ["Invert Match", "Find lines that do not match."], ["Explicit Pattern", "Give the search pattern explicitly."], ["Regular Expression", "Search with a regular expression."],
        ] },
        { name: "Results", options: [
            ["Show Line Number", "Include matching line numbers."], ["Count Matches", "Show a match count."], ["Only Matching Text", "Show only matching text."],
            ["Show Filename", "Include file names in results."], ["Hide Filename", "Omit file names from results."], ["Find By Filename", "Search using a file name."],
        ] },
        { name: "Files and folders", options: [
            ["Recursive Search", "Search inside subfolders."], ["Include Files", "Search only included file names."],
            ["Exclude Files", "Skip matching file names."], ["Exclude Directories", "Skip matching folders."],
        ] },
    ] },
    sed: { description: "Edit text streams and files", groups: [
        { name: "Substitution", options: [
            ["Case Insensitive", "Ignore letter case when matching."], ["Replace All", "Replace every match on a line."],
            ["Replace Occurrence", "Replace a specific match on a line."], ["Regex Substitution", "Replace text matched by a regular expression."],
            ["Alternate Delimiter", "Use a different separator in an expression."],
        ] },
        { name: "Input and output", options: [
            ["Print Changes", "Show changed lines."], ["Quiet Output", "Suppress automatic output."],
            ["Expression Option", "Supply an editing expression."], ["Script File", "Read expressions from a script file."],
            ["Edit In Place", "Change a file directly."], ["Save a backup", "Keep a copy before editing a file."],
            ["Multiple Expressions", "Apply more than one expression."],
        ] },
        { name: "Addresses and lines", options: [
            ["Line Address", "Target a line number."], ["Pattern Address", "Target lines matching a pattern."],
            ["Last Line Address", "Target the final line."], ["Address Range", "Target a range of lines."],
            ["Negated Address", "Target lines outside an address."], ["Delete Lines", "Remove targeted lines."],
            ["Print Lines", "Print targeted lines."],
        ] },
    ] },
};

export const commandOptions = command => COMMANDS[command].groups.flatMap(group => group.options.map(([name]) => name));
