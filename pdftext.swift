// Prints the text of a PDF using macOS PDFKit. Usage: swift pdftext.swift file.pdf
import Foundation
import PDFKit

guard CommandLine.arguments.count > 1,
      let doc = PDFDocument(url: URL(fileURLWithPath: CommandLine.arguments[1])) else {
    FileHandle.standardError.write("cannot open PDF\n".data(using: .utf8)!)
    exit(1)
}
for i in 0..<doc.pageCount {
    print("\n[page \(i + 1)]\n" + (doc.page(at: i)?.string ?? ""))
}
