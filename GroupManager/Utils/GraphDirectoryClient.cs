using Newtonsoft.Json;
using System;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Claims;
using System.Threading.Tasks;

namespace GroupManager.Utils
{
    internal sealed class GraphDirectoryClient
    {
        private static readonly HttpClient SharedHttpClient = new HttpClient();
        private readonly HttpClient http;
        private readonly Func<string, Task<string>> acquireToken;

        internal GraphDirectoryClient() : this(SharedHttpClient, GetGraphAccessToken) { }

        internal GraphDirectoryClient(HttpClient http, Func<string, Task<string>> acquireToken)
        {
            this.http = http;
            this.acquireToken = acquireToken;
        }

        internal async Task<T> GetFirstPageAsync<T>(string endpoint, string scope)
        {
            var token = await acquireToken(scope);
            using (var request = new HttpRequestMessage(HttpMethod.Get, endpoint))
            {
                request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
                using (var response = await http.SendAsync(request))
                {
                    response.EnsureSuccessStatusCode();
                    return JsonConvert.DeserializeObject<T>(await response.Content.ReadAsStringAsync());
                }
            }
        }

        private static async Task<string> GetGraphAccessToken(string scope)
        {
            var client = MsalAppBuilder.BuildConfidentialClientApplication();
            var account = await client.GetAccountAsync(ClaimsPrincipal.Current.GetMsalAccountId());
            var result = await client.AcquireTokenSilent(new[] { scope }, account).ExecuteAsync();
            return result.AccessToken;
        }
    }
}
