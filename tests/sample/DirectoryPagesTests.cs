using GroupManager.Controllers;
using GroupManager.Models;
using GroupManager.Utils;
using Microsoft.Identity.Client;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Claims;
using System.Security.Principal;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Mvc;

namespace GroupManager.Tests
{
    [TestClass]
    public class DirectoryPagesTests
    {
        private IPrincipal original;
        private StubTransport transport;
        private HttpClient http;
        private int tokenRequests;

        [TestInitialize]
        public void SetUp()
        {
            original = Thread.CurrentPrincipal;
            Thread.CurrentPrincipal = new ClaimsPrincipal(new ClaimsIdentity(new[] {
                new Claim(Globals.TenantIdClaimType, "example-tenant")
            }, "test"));
            transport = new StubTransport();
            http = new HttpClient(transport);
        }

        [TestCleanup]
        public void TearDown()
        {
            http.Dispose();
            Thread.CurrentPrincipal = original;
        }

        [TestMethod]
        public async Task UsersReturnsBasicDirectoryPage()
        {
            transport.Json = @"{""value"":[{""id"":""u1"",""displayName"":""Example User"",""jobTitle"":""Engineer"",""mail"":""user@example.invalid""}]}";
            var view = (ViewResult)await new UsersController(ClientFor("user.readbasic.all")).Index();
            VerifyRequest("users");
            Assert.AreEqual("example-tenant", view.ViewData["TenantId"]);
            var user = ((List<User>)view.Model).Single();
            CollectionAssert.AreEqual(new[] { "u1", "Example User", "Engineer", "user@example.invalid" },
                new[] { user.id, user.displayName, user.jobTitle, user.mail });
        }

        [TestMethod]
        public async Task GroupsReturnsApprovedDirectoryPage()
        {
            transport.Json = @"{""value"":[{""id"":""g1"",""displayName"":""Example Group"",""description"":""Test group"",""mailNickname"":""example""}]}";
            var view = (ViewResult)await new GroupsController(ClientFor("group.read.all")).Index();
            VerifyRequest("groups");
            Assert.AreEqual("example-tenant", view.ViewData["TenantId"]);
            var group = ((List<Group>)view.Model).Single();
            CollectionAssert.AreEqual(new[] { "g1", "Example Group", "Test group", "example" },
                new[] { group.id, group.displayName, group.description, group.mailNickname });
        }

        [TestMethod]
        public async Task GroupsMissingConsentShowsPermissionsRequired()
        {
            var result = await new GroupsController(ClientFor("group.read.all", "invalid_grant")).Index();
            VerifyRedirect(result, "/Account/PermissionsRequired");
        }

        [TestMethod]
        public async Task GroupsMissingAccountSignsInAndReturnsToGroups()
        {
            var result = await new GroupsController(ClientFor("group.read.all", "user_null")).Index();
            VerifyRedirect(result, "/Account/SignIn/?redirectUrl=/Groups");
        }

        [TestMethod]
        public async Task UsersInteractionRequiredSignsIn()
        {
            var result = await new UsersController(ClientFor("user.readbasic.all", "invalid_grant")).Index();
            VerifyRedirect(result, "/Account/SignIn");
        }

        private GraphDirectoryClient ClientFor(string expectedScope, string errorCode = null)
        {
            return new GraphDirectoryClient(http, scope =>
            {
                tokenRequests++;
                Assert.AreEqual(expectedScope, scope);
                return errorCode == null ? Task.FromResult("mock-response")
                    : Task.FromException<string>(new MsalUiRequiredException(errorCode, "Mock interaction required"));
            });
        }

        private void VerifyRequest(string resource)
        {
            Assert.AreEqual(1, tokenRequests);
            Assert.AreEqual(1, transport.Calls);
            Assert.AreEqual("GET", transport.Method);
            Assert.AreEqual("https://graph.microsoft.com/v1.0/" + resource, transport.Url);
            Assert.AreEqual("Bearer mock-response", transport.Authorization);
        }

        private void VerifyRedirect(ActionResult result, string url)
        {
            Assert.AreEqual(1, tokenRequests);
            Assert.AreEqual(0, transport.Calls);
            Assert.AreEqual(url, ((RedirectResult)result).Url);
        }

        private sealed class StubTransport : HttpMessageHandler
        {
            public string Json, Method, Url, Authorization;
            public int Calls;

            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
            {
                Calls++;
                Method = request.Method.Method;
                Url = request.RequestUri.AbsoluteUri;
                Authorization = request.Headers.Authorization?.ToString();
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) {
                    Content = new StringContent(Json)
                });
            }
        }
    }
}
