import CoreGraphics
import Foundation

/// One line of iCTRL's `page_source` text.
public struct ScreenNode: Equatable, Sendable {
    public let depth: Int
    public let type: String
    public let label: String
    public let value: String
    public let id: String
    public let frame: CGRect
    public let parent: Int?

    var isField: Bool { ["TextField", "SecureTextField", "SearchField", "TextView"].contains(type) }
    var isSecure: Bool { type == "SecureTextField" }
    /// Reacts to a tap as a whole, so its name counts and not the name of a picture inside of it.
    var isPressable: Bool {
        isField || ["Button", "Cell", "Link", "Icon", "Key", "Switch", "Slider", "SegmentedControl", "Picker", "PickerWheel"]
            .contains(type)
    }
    /// Takes the tap, but what is drawn inside of it at this place is not in the tree.
    var isOpaque: Bool {
        ["WebView", "Alert", "Sheet", "Keyboard", "NavigationBar", "TabBar", "Toolbar"].contains(type)
    }
    /// Only holds other elements. Its name, such as the app's, says nothing about the place.
    var isContainer: Bool {
        isOpaque || ["Application", "Window", "Table", "CollectionView", "ScrollView"].contains(type)
    }
}

/// The accessibility tree as iCTRL writes it: two spaces for each level, then
/// `Type, label: '…', value: '…', id: '…', {{x, y}, {w, h}}` with empty parts left out.
/// The text in quotes is not escaped and can hold line breaks.
public struct ScreenTree: Sendable {
    public let nodes: [ScreenNode]

    private static let head = try! NSRegularExpression(pattern: "\\A( *)([A-Z][A-Za-z]*[0-9]*)(?=, )")
    private static let tail = try! NSRegularExpression(
        pattern: ", \\{\\{(-?[0-9]+), (-?[0-9]+)\\}, \\{(-?[0-9]+), (-?[0-9]+)\\}\\}\\z"
    )

    /// `count` is the number of elements iCTRL says it wrote. A text on the screen that was made to
    /// look like another element does not match it, and then nothing in the tree can be trusted.
    public init?(source: String, count: Int) {
        var found: [ScreenNode] = []
        var open: [Int] = [] // the elements around the current line
        var pending = ""
        // By scalar: for Swift "\r\n" is one character.
        for piece in source.unicodeScalars.split(separator: "\n", omittingEmptySubsequences: false) {
            let line = pending.isEmpty ? String(piece) : pending + "\n" + String(piece)
            guard let node = Self.read(line) else {
                pending = line
                if pending.utf8.count > 50_000 { return nil }
                continue
            }
            pending = ""
            while let last = open.last, found[last].depth >= node.depth { open.removeLast() }
            found.append(ScreenNode(
                depth: node.depth, type: node.type, label: node.label, value: node.value,
                id: node.id, frame: node.frame, parent: open.last
            ))
            open.append(found.count - 1)
        }
        guard pending.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !found.isEmpty, found.count == count
        else { return nil }
        nodes = found
    }

    /// The element in this text, or nil while its frame has not come yet.
    private static func read(_ line: String) -> ScreenNode? {
        let text = line as NSString
        let all = NSRange(location: 0, length: text.length)
        guard let end = tail.firstMatch(in: line, range: all),
              let start = head.firstMatch(in: line, range: all),
              NSMaxRange(start.range) <= end.range.location
        else { return nil }
        let numbers = (1...4).map { Double(text.substring(with: end.range(at: $0))) ?? 0 }
        var rest = text.substring(with: NSRange(
            location: NSMaxRange(start.range),
            length: end.range.location - NSMaxRange(start.range)
        ))

        /// Takes `, name: '…'` off the front. It ends where one of the parts that can follow begins.
        func take(_ name: String, before following: [String]) -> String {
            let opening = ", \(name): '"
            guard rest.hasPrefix(opening) else { return "" }
            rest.removeFirst(opening.count)
            let ends = following.compactMap { rest.range(of: "', \($0): '")?.lowerBound }
            if let cut = ends.min() {
                let part = String(rest[..<cut])
                rest = String(rest[rest.index(after: cut)...])
                return part
            }
            let part = rest.hasSuffix("'") ? String(rest.dropLast()) : rest
            rest = ""
            return part
        }
        let label = take("label", before: ["value", "id"])
        let value = take("value", before: ["id"])
        let id = take("id", before: [])
        return ScreenNode(
            depth: start.range(at: 1).length / 2,
            type: text.substring(with: start.range(at: 2)),
            label: label.trimmingCharacters(in: .whitespacesAndNewlines),
            value: value,
            id: id,
            frame: CGRect(x: numbers[0], y: numbers[1], width: numbers[2], height: numbers[3]),
            parent: nil
        )
    }

    private func inside(_ index: Int) -> Range<Int> {
        var end = index + 1
        while end < nodes.count, nodes[end].depth > nodes[index].depth { end += 1 }
        return (index + 1)..<end
    }

    private func words(inside index: Int) -> String {
        nodes[inside(index)].map(\.label).filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// What a tap at this place presses, or nil when the tree does not say.
    public func target(at point: CGPoint, app: String) -> (target: Target, node: ScreenNode)? {
        // Later elements are drawn on top of earlier ones, and children on top of their parents.
        let here = nodes.indices.filter { nodes[$0].frame.width > 0 && nodes[$0].frame.height > 0 && nodes[$0].frame.contains(point) }
        var found: Int?
        for index in here.reversed() {
            let node = nodes[index]
            if node.isOpaque { return nil }
            if node.isContainer { continue }
            let named = !node.label.isEmpty || (["Image", "StaticText"].contains(node.type) && !node.id.isEmpty)
            if node.isPressable || named {
                found = index
                break
            }
        }
        guard let top = found else { return nil }

        var pressed = top
        var next: Int? = top
        while let index = next, !nodes[index].isContainer {
            if nodes[index].isPressable {
                pressed = index
                break
            }
            next = nodes[index].parent
        }
        let node = nodes[pressed]
        var name = node.label
        if name.isEmpty { name = nodes[top].label }
        if name.isEmpty { name = words(inside: pressed) }
        // Whatever is risky here is what the user must hear about.
        if !Safety.isRiskyName(name) || name.count > 60 {
            let risky = here.last {
                !nodes[$0].isContainer && nodes[$0].label.count <= 60 && Safety.isRiskyName(nodes[$0].label)
            }
            if let risky { name = nodes[risky].label }
        }

        var dialog = ""
        next = node.parent
        while let index = next {
            if ["Alert", "Sheet"].contains(nodes[index].type) {
                let said = nodes[inside(index)].filter { $0.type == "StaticText" }.map(\.label)
                dialog = String(([nodes[index].label] + said).filter { !$0.isEmpty }.joined(separator: " ").prefix(200))
                break
            }
            next = nodes[index].parent
        }
        return (
            Target(
                name: name,
                id: node.id.isEmpty ? nodes[top].id : node.id,
                app: app,
                elementType: node.type,
                button: node.type == "Button",
                clickable: node.isPressable && !node.isField,
                toggle: node.type == "Switch",
                editable: node.isField,
                password: node.isSecure,
                dialog: dialog
            ),
            node
        )
    }

    /// The field that has the focus. iCTRL does not report it, so it follows from the last tap, or
    /// from there being no other field. nil when a password field could have it instead.
    public func focused(app: String, lastTap: ScreenNode?, wholePage: Bool) -> Target? {
        let fields = nodes.filter { $0.isField && $0.frame.width > 0 && $0.frame.height > 0 }
        var found: ScreenNode?
        if let last = lastTap, last.isField {
            // The keyboard may have pushed it up or down.
            found = fields
                .filter { $0.type == last.type && $0.id == last.id && abs($0.frame.minX - last.frame.minX) <= 2 }
                .min { abs($0.frame.minY - last.frame.minY) < abs($1.frame.minY - last.frame.minY) }
        }
        if found == nil, wholePage || lastTap != nil, fields.count == 1 || !fields.contains(where: \.isSecure) {
            found = fields.last
        }
        guard let field = found else { return nil }
        return Target(
            name: field.label,
            id: field.id,
            app: app,
            elementType: field.type,
            editable: true,
            password: field.isSecure
        )
    }
}
