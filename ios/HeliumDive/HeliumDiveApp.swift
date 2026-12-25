import SwiftUI

@main
struct HeliumDiveApp: App {
    @StateObject private var controller = Controller()

    var body: some Scene {
        WindowGroup {
            MainView(controller: controller)
                .preferredColorScheme(.dark)
                .task {
                    await controller.refreshStatus()
                }
        }
    }
}
